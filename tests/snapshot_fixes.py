"""Offline regression tests for snapshot.py: a check for each finding of the independent reviews of the procedure,
plus an end-to-end take -> status -> verify over a fake coord. Each check's text opens with the label of the finding
it encodes, as the author tracked the rounds (R4/, R11/ and the like name the review cycle the check was written in);
it is a history, not an index, and the reports themselves are the plan-library investigation_report artifacts
factory-horizon-s0-snapshot-review-r1-report onwards. Nothing reaches the network: http.client sends raise,
time.sleep only records, time.monotonic is a hand clock, and JWT_FILE points at unsigned fake tokens. Git repos and
snapshot directories are built under a scratch directory in $TMPDIR, and git runs with no config but each repository's
own and no excludes or attributes file from outside it (isolate_git), so a box whose git signs commits, installs hooks
or ignores files runs the suite all the same.

Usage: python3 -I snapshot_fixes.py <snapshot.py>   (tests/test_snapshot_suites.py runs it under pytest)
  SNAPTEST_PINNED_READ  pinned-read.sh, when it is not qontinui-claude-config/scripts/lib/pinned-read.sh in a
                        directory above this file or above <snapshot.py>
  SNAPTEST_KEEP=<dir>   also copy the end-to-end take's snapshot to <dir>/2026-12-07, a complete snapshot directory
                        for snapshot_ledger.py, and write the end-to-end verify run, its lines and then `exit <n>`, to
                        <dir>/verify-e2e.out
Exits 0 when every check passes, 1 when any fails."""
import argparse
import ast
import base64
import collections
import contextlib
import copy
import gzip
import http.client
import importlib.util
import inspect
import io
import itertools
import json
import os
import random
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import types
import time
import urllib.parse
import uuid

if sys.platform == "win32":
    sys.exit("the weekly run refuses native Windows and these checks assume Linux or WSL; NOT RUN")


def find_pinned_read(*starts: str) -> str:
    """pinned-read.sh, the helper snapshot.py reads git refs through: $SNAPTEST_PINNED_READ when it is set, else
    qontinui-claude-config/scripts/lib/pinned-read.sh in the nearest directory, above each start in turn, that holds
    one. Published in qontinui-dev-notes ledgers/horizon/tests/, this suite finds the workspace's own copy that way.
    Exits 2, naming the variable, when neither finds a file."""
    named = os.environ.get("SNAPTEST_PINNED_READ")
    if named:
        if not os.path.isfile(named):
            print(f"SNAPTEST_PINNED_READ names no file: {named}", file=sys.stderr)
            sys.exit(2)
        return os.path.abspath(named)
    for start in starts:
        here = os.path.dirname(os.path.abspath(start))
        while True:
            found = os.path.join(here, "qontinui-claude-config", "scripts", "lib", "pinned-read.sh")
            if os.path.isfile(found):
                return found
            if os.path.dirname(here) == here:
                break
            here = os.path.dirname(here)
    print("pinned-read.sh not found above this suite or the snapshot.py under test: set SNAPTEST_PINNED_READ to "
          "qontinui-claude-config/scripts/lib/pinned-read.sh", file=sys.stderr)
    sys.exit(2)


def isolate_git() -> None:
    """Run every git this suite starts, and every git snapshot.py and pinned-read.sh start under it, with no config
    but the repository's own and no excludes or attributes file from outside it. The box's global or system config can
    sign commits (commit.gpgsign), install hooks (init.templateDir, core.hooksPath) or change git's defaults; and git
    reads three files that are no config entry: the per-user excludes and attributes ($XDG_CONFIG_HOME/git/ignore and
    git/attributes, else under ~/.config), which can keep a snapshot's .gz files out of `git add -A` or rewrite a CRLF
    file's blob, and the system attributes. No check here is about any of that: a box whose git signs commits or
    ignores files must run this suite all the same. So core.excludesFile and core.attributesFile are the empty
    /dev/null at command scope, and GIT_ATTR_NOSYSTEM drops the system attributes. A GIT_* variable the caller set (a
    hook's GIT_DIR or GIT_INDEX_FILE, a GIT_CONFIG_PARAMETERS or GIT_CONFIG_COUNT) is dropped first, and the identity
    is set. Repos are made with --template= and --object-format=sha1, and two defaults set below, once the scratch
    directory exists, make either pin a check: git's default object format is SHA-256 (GIT_DEFAULT_HASH, Git 3.0's
    stated default), whose 64-hex shas snapshot.py refuses, and the default template (GIT_TEMPLATE_DIR) holds a
    pre-commit hook that refuses every commit, so a repository made without the pins fails the suite."""
    for key in [k for k in os.environ if k.startswith("GIT_")]:
        del os.environ[key]
    os.environ.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_ATTR_NOSYSTEM="1",
                      GIT_CONFIG_COUNT="2", GIT_CONFIG_KEY_0="core.excludesFile", GIT_CONFIG_VALUE_0=os.devnull,
                      GIT_CONFIG_KEY_1="core.attributesFile", GIT_CONFIG_VALUE_1=os.devnull, GIT_AUTHOR_NAME="t",
                      GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")


SCRIPT = os.path.abspath(sys.argv[1])
PINNED = find_pinned_read(__file__, SCRIPT)
isolate_git()
os.environ.pop("COORD_DEVICE_JWT", None)
spec = importlib.util.spec_from_file_location("snap", SCRIPT)
snap = importlib.util.module_from_spec(spec)
spec.loader.exec_module(snap)


def _no_network(*a, **k):
    raise RuntimeError("network disabled in this harness")


http.client.HTTPConnection.request = _no_network
http.client.HTTPSConnection.request = _no_network
SLEEPS: list = []
snap.time.sleep = SLEEPS.append
CLOCK = [1000.0]
snap.time.monotonic = lambda: CLOCK[0]
TODAY = ["2026-12-07"]  # the run's UTC date, as take sees it: each fake take sets it to its --date
snap.utc_today = lambda: TODAY[0]
# The scratch directory goes under $TMPDIR (else the platform default), never beside this file, so a run over a
# read-only or shared copy of the suite (a review packet) leaves nothing in it.
TMP = tempfile.mkdtemp(prefix="snaptest-")
# The two defaults isolate_git's docstring names, which every git init and clone here must override.
HOSTILE_TEMPLATE = os.path.join(TMP, "hostile-template")
os.makedirs(os.path.join(HOSTILE_TEMPLATE, "hooks"))
with open(os.path.join(HOSTILE_TEMPLATE, "hooks", "pre-commit"), "w") as fh:
    fh.write("#!/bin/sh\nexit 1\n")
os.chmod(os.path.join(HOSTILE_TEMPLATE, "hooks", "pre-commit"), 0o755)
os.environ.update(GIT_DEFAULT_HASH="sha256", GIT_TEMPLATE_DIR=HOSTILE_TEMPLATE)
snap.JWT_FILE = os.path.join(TMP, "fake-jwt")

# A stand-in for the qontinui-dev-notes checkout whose personal data scan take redacts by. ALLOWED is the one address
# its allowlist holds; every address here is made up. new_repo starts each repository from the rules' commit, as the
# snapshot's own repository holds them in life: verify reads the rules there.
ALLOWED = "contact" + "@" + "allowed-host.com"
SCANNER = os.environ.get("SNAPTEST_SCANNER") or os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                             "scanner_stub.py")
RULES_ROOT = os.path.join(TMP, "rules")
os.makedirs(os.path.join(RULES_ROOT, "scripts"))
shutil.copy(SCANNER, os.path.join(RULES_ROOT, snap.SCANNER_PATH))
with open(os.path.join(RULES_ROOT, snap.ALLOWLIST_PATH), "w", encoding="utf-8") as fh:
    fh.write(f"# a made-up address\n{snap.sha256(ALLOWED.encode())}  # allowed\n")
subprocess.run(["git", "init", "-q", "--template=", "--object-format=sha1", "-b", "main", RULES_ROOT], check=True)
subprocess.run(["git", "-C", RULES_ROOT, "add", "-A"], check=True)
subprocess.run(["git", "-C", RULES_ROOT, "commit", "-q", "--no-verify", "-m", "the rules"], check=True)
RULES_COMMIT = subprocess.run(["git", "-C", RULES_ROOT, "rev-parse", "HEAD"], check=True, capture_output=True,
                              text=True).stdout.strip()
RealCoord = snap.Coord
FAILS: list = []


def evals_repo(name, script=SCRIPT):
    """A qontinui-factory-evals checkout whose one commit holds <script> at weekly/snapshot.py: the --evals-root take
    checks the running procedure against, and verify reads a horizon-snapshot/9 snapshot's procedure from. Returns
    (the checkout, its commit). Made with --template= and --object-format=sha1, as every repository here."""
    repo = os.path.join(TMP, name)
    os.makedirs(os.path.join(repo, "weekly"))
    subprocess.run(["git", "init", "-q", "--template=", "--object-format=sha1", "-b", "main", repo], check=True)
    shutil.copy(script, os.path.join(repo, "weekly", "snapshot.py"))
    subprocess.run(["git", "-C", repo, "add", "-A"], check=True)
    subprocess.run(["git", "-C", repo, "commit", "-q", "--no-verify", "-m", "the procedure"], check=True)
    commit = subprocess.run(["git", "-C", repo, "rev-parse", "HEAD"], check=True, capture_output=True,
                            text=True).stdout.strip()
    return repo, commit


EVALS, EVALS_COMMIT = evals_repo("evals")
T1, T2 = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"
ACTING = {"source": "owner_routed", "tenant_id": T1, "tenant_slug": "t1"}  # the tenant a fake card answers in
D1, D2 = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa", "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"


def check(ok, what):
    print(("PASS " if ok else "FAIL ") + what)
    if not ok:
        FAILS.append(what)


def b64(obj):
    return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")


def fake_jwt(**claims):
    claims.setdefault("exp", int(time.time()) + 4 * 3600)
    return b64({"alg": "none"}) + "." + b64(claims) + ".sig"


BUMP = [0]


def write_token(tok, keep_mtime=False):
    before = os.stat(snap.JWT_FILE) if os.path.exists(snap.JWT_FILE) else None
    with open(snap.JWT_FILE, "w") as fh:
        fh.write(tok)
    st = os.stat(snap.JWT_FILE)
    if keep_mtime and before is not None:
        os.utime(snap.JWT_FILE, ns=(before.st_atime_ns, before.st_mtime_ns))
    else:
        BUMP[0] += 10**9
        os.utime(snap.JWT_FILE, ns=(st.st_atime_ns, st.st_mtime_ns + BUMP[0]))


def quiet(fn, *a):
    """Call fn with its output captured. A verb (cmd_take, cmd_status, cmd_verify) answers with an exit code, never
    a traceback: an exception one raises is a FAIL of its own, and the call reads as exit 99, so the checks after it
    still run. An exception from any other function propagates."""
    out, err = io.StringIO(), io.StringIO()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = fn(*a)
    except Exception as exc:
        if not fn.__name__.startswith("cmd_"):
            raise
        check(False, f"{fn.__name__} answers with an exit code, and raised {type(exc).__name__}: {str(exc)[:160]}")
        rc = 99
    return rc, out.getvalue(), err.getvalue()


# ── credential: A5, A13 ─────────────────────────────────────────────────────

write_token(fake_jwt(device_id=D1))
cred = snap.Credential()
try:
    cred.token()
    check(False, "A5 a first token with no tenant_id is refused")
except snap.CredentialError as exc:
    check(cred.tenant_id is None and "no tenant_id" in str(exc), "A5 a first token with no tenant_id is refused; the run stays unpinned")
write_token(fake_jwt(tenant_id=T1))
try:
    snap.Credential().token()
    check(False, "A5 a token with no device is refused")
except snap.CredentialError as exc:
    check("no device_id" in str(exc), "A5 a token with no device_id and no sub is refused")
write_token(fake_jwt(tenant_id=T1, device_id=D1))
cred = snap.Credential()
cred.token()
write_token(fake_jwt(tenant_id=T2, device_id=D2))
try:
    cred.token()
    check(False, "A5 a token naming another tenant and device is refused once pinned")
except snap.CredentialError:
    check(cred.tenant_id == T1 and cred.device_id == D1, "A5 a token naming another tenant and device is refused once pinned")
for label, tok in (("exp='soon'", fake_jwt(tenant_id=T1, device_id=D1, exp="soon")),
                   ("exp=NaN", fake_jwt(tenant_id=T1, device_id=D1, exp=float("nan"))),
                   ("exp=true", fake_jwt(tenant_id=T1, device_id=D1, exp=True)),
                   ("a list payload", b64({"alg": "none"}) + "." + b64([1, 2]) + ".sig"),
                   ("a payload that is not base64 JSON", "aaa.%%%.sig"),
                   ("no dots", "garbage")):
    write_token(tok)
    try:
        snap.Credential().token()
        check(False, f"A13 {label} raises CredentialError")
    except snap.CredentialError:
        check(True, f"A13 {label} raises CredentialError")
    except Exception as exc:  # noqa: BLE001
        check(False, f"A13 {label} raises CredentialError (got {type(exc).__name__})")
write_token(fake_jwt(tenant_id=T1, device_id=D1))
os.environ["COORD_DEVICE_JWT"] = "not.a-jwt"
try:
    check(snap.Credential().token() != "not.a-jwt", "an unparseable $COORD_DEVICE_JWT is passed over for the file")
finally:
    os.environ.pop("COORD_DEVICE_JWT")
rc, _, err = quiet(snap.cmd_take, argparse.Namespace(out=os.path.join(TMP, "never", "2026-12-07"), first=True, prev_root=None,
                                                     prev_dir=None, prev_ref="HEAD", pinned_read=PINNED,
                                                     date="2026-12-07", workers=1, mcp_workers=1,
                                                     min_credential_minutes=60, tenant=T2, limit_units=0,
                                                     phase=1, procedure_commit=EVALS_COMMIT, evals_root=EVALS,
                                  rules_root=RULES_ROOT, rules_ref="HEAD"))
check(rc == 2 and "not --tenant" in err, "take --tenant refuses a credential naming another tenant (exit 2)")

# ── transport: A3, A4 ───────────────────────────────────────────────────────

SCRIPTED: dict = {"statuses": [], "default": 200, "sent": 0, "tokens": []}


class Resp:
    def __init__(self, status):
        self.status = status

    def read(self):
        if SCRIPTED.get("body") is not None and self.status == 200:
            return SCRIPTED["body"]
        if SCRIPTED.get("body_503") is not None and self.status == 503:
            return SCRIPTED["body_503"]
        return json.dumps({"citations": []} if self.status == 200 else {"error": self.status}).encode()

    def getheader(self, name):
        return SCRIPTED.get("retry_after") if name == "Retry-After" and self.status == 503 else None


class Conn:
    def request(self, method, url, body=None, headers=None):
        SCRIPTED["sent"] += 1
        SCRIPTED["tokens"].append(headers["Authorization"][len("Bearer "):])

    def getresponse(self):
        return Resp(SCRIPTED["statuses"].pop(0) if SCRIPTED["statuses"] else SCRIPTED["default"])

    def close(self):
        pass


RealCoord._conn = lambda self: Conn()
write_token(fake_jwt(tenant_id=T1, device_id=D1))
cred = snap.Credential()
coord = RealCoord(cred, base="http://127.0.0.1:1")
SCRIPTED["default"] = 503
for _ in range(snap.BREAKER_THRESHOLD):
    coord.get("/x", door="citations")
check(coord.breaker_open("citations"), "A3 twelve requests failing after their retries open the breaker")
sent = SCRIPTED["sent"]
status, doc = coord.get("/x", door="citations")
check(status is None and "breaker open" in str(doc) and SCRIPTED["sent"] == sent,
      "A3 an open breaker refuses at once and sends nothing")
SCRIPTED["default"] = 200
CLOCK[0] += snap.BREAKER_COOL_DOWN + 1
status, _ = coord.get("/x", door="citations")
check(status == 200 and not coord.breaker_open("citations"),
      "A3 after the cool-down one probe goes through, and its success closes the breaker")
SCRIPTED["default"] = 503
for _ in range(snap.BREAKER_THRESHOLD):
    coord.get("/x", door="citations")
CLOCK[0] += snap.BREAKER_COOL_DOWN + 1
status, _ = coord.get("/x", door="citations")
refused, why = coord.get("/x", door="citations")
report = coord.breaker_report()["citations"]
check(status == 503 and coord.breaker_open("citations") and refused is None and "breaker open" in str(why)
      and report["opened"] == 2 and report["closed_by_success"] == 1 and report["open_now"],
      f"A3 a failed probe opens the breaker for another cool-down ({report})")
rows = [{"state": "UNKNOWN"}]
SCRIPTED["default"] = 200
before = len(SLEEPS)


def reread_one(_item):
    st, _ = coord.get("/x", door="citations")
    return {"state": "ok" if st == 200 else "UNKNOWN"}


got = snap.reread_unknown(rows, ["u"], reread_one, 1, "t", lambda i, r: {"state": "UNKNOWN"}, coord, "citations")
check(got == 1 and rows[0]["state"] == "ok" and snap.REREAD_DELAY in SLEEPS[before:],
      "A3 a re-read pass waits REREAD_DELAY, resets the open breaker, and recovers the row")
# a probe that ends on a credential fault is released, so the next request probes instead
SCRIPTED["default"] = 503
coord = RealCoord(cred, base="http://127.0.0.1:1")
for _ in range(snap.BREAKER_THRESHOLD):
    coord.get("/x", door="verdicts")
CLOCK[0] += snap.BREAKER_COOL_DOWN + 1
write_token(fake_jwt(tenant_id=T1, device_id=D1, exp=int(time.time()) + 30))
status, doc = coord.get("/x", door="verdicts")
write_token(fake_jwt(tenant_id=T1, device_id=D1, jti="fresh"))
SCRIPTED["default"] = 200
status2, _ = coord.get("/x", door="verdicts")
check(status is None and "credential" in str(doc) and status2 == 200 and not coord.breaker_open("verdicts"),
      "A3 a probe ended by a credential fault is released: the next request probes and closes the breaker")

coord = RealCoord(cred, base="http://127.0.0.1:1")
SCRIPTED["default"] = 401
for _ in range(20):
    status, _ = coord.get("/y", door="verdicts")
check(status == 401 and not coord.breaker_open("verdicts") and not coord.breaker_report(),
      "A4 twenty 401s open no breaker")
SCRIPTED["default"] = 403
for _ in range(20):
    status, _ = coord.get("/z", door="launch-budget")
check(status == 403 and not coord.breaker_open("launch-budget"), "A4 twenty 403s open no breaker")
tok_a = fake_jwt(tenant_id=T1, device_id=D1, jti="a")
tok_b = fake_jwt(tenant_id=T1, device_id=D1, jti="b")
write_token(tok_a)
cred2 = snap.Credential()
coord2 = RealCoord(cred2, base="http://127.0.0.1:1")
cred2.token()
write_token(tok_b, keep_mtime=True)  # new bytes, same mtime: only a re-read forced by the 401 sees them
SCRIPTED.update(statuses=[401], default=200, tokens=[])
status, _ = coord2.get("/y", door="verdicts")
check(status == 200 and SCRIPTED["tokens"] == [tok_a, tok_b],
      "A4 a 401 re-reads the credential file, and the one resend carries the token it now holds")

# R14/P-4: coord's degraded /health (a 503 naming a build) is an answer, final at once through the real request loop;
# a 503 from /health naming no build (a proxy's) is retried as any 503
coord_h = RealCoord(cred2, base="http://127.0.0.1:1")
SCRIPTED.update(statuses=[503], default=200, tokens=[], body=None,
                body_503=json.dumps({"status": "degraded", "build_sha": "a" * 40, "built_at": "2026-12-08T00:00:00Z",
                                     "schema_version": 1}).encode())
sent, slept = SCRIPTED["sent"], len(SLEEPS)
build_h = snap.read_coord_build(coord_h)
health_door = coord_h.breakers.get("health") or {}
check(build_h.get("http_status") == 503 and build_h.get("build_sha") == "a" * 40 and "error" not in build_h
      and SCRIPTED["sent"] == sent + 1 and coord_h.retries == 0 and len(SLEEPS) == slept
      and health_door.get("failing") == 0,
      f"R14/P-4 a degraded /health (a 503 naming a build) is read at once: sent once, never retried or waited on, and "
      f"an answer on the health door, not a failure ({SCRIPTED['sent'] - sent} sent, {coord_h.retries} retried, "
      f"{health_door})")
SCRIPTED.update(statuses=[503], body_503=json.dumps({"message": "Service Unavailable"}).encode(),
                body=json.dumps({"status": "ok", "build_sha": "b" * 40}).encode())
sent, retried = SCRIPTED["sent"], coord_h.retries
build_p = snap.read_coord_build(coord_h)
check(build_p.get("http_status") == 200 and build_p.get("build_sha") == "b" * 40 and SCRIPTED["sent"] == sent + 2
      and coord_h.retries == retried + 1,
      f"R14/P-4 a 503 from /health that names no build (a proxy's) is retried as any 503 ({build_p})")
# A degraded answer is final only when it names a commit sha: a build_sha that is not one names no build the manifest
# can record (read_coord_build reads it as an error), so that 503 is retried as any 503 too
for not_sha in ("unknown", "a" * 12):
    SCRIPTED.update(statuses=[503], body_503=json.dumps({"status": "degraded", "build_sha": not_sha}).encode(),
                    body=json.dumps({"status": "ok", "build_sha": "c" * 40}).encode())
    sent, retried = SCRIPTED["sent"], coord_h.retries
    build_n = snap.read_coord_build(coord_h)
    check(build_n.get("http_status") == 200 and build_n.get("build_sha") == "c" * 40 and "error" not in build_n
          and SCRIPTED["sent"] == sent + 2 and coord_h.retries == retried + 1,
          f"R14/P-4 a degraded 503 from /health whose build_sha {not_sha!r} is not a commit sha is retried as any 503 "
          f"({build_n})")
SCRIPTED.update(body=None, body_503=None)

# ── read_finding: A16; timestamps and titles: A17 ───────────────────────────


class FindingsCoord:
    def __init__(self, answer):
        self.answer = answer

    def get(self, path, params=None, door=None, final=None):
        return self.answer(params["finding_id"])


fid, other, newer = str(uuid.UUID(int=1)), str(uuid.UUID(int=2)), str(uuid.UUID(int=3))
row = snap.read_finding(FindingsCoord(lambda f: (200, {"findings": [{"finding_id": other}]})), fid)
check(row["state"] == "UNKNOWN" and row["cause"] == "wrong_row", "A16 a row for another id is UNKNOWN (wrong_row)")
row = snap.read_finding(FindingsCoord(lambda f: (200, {"findings": [{"finding_id": other}, {"finding_id": fid, "body": "b"}]})), fid)
check(row["state"] == "ok" and row["finding"]["finding_id"] == fid, "A16 the row for the id asked is taken from a mixed page")
row = snap.read_finding(FindingsCoord(lambda f: (200, {"findings": [], "superseded_by": newer}) if f == fid
                                      else (200, {"findings": [{"finding_id": newer}]})), fid)
check(row["state"] == "ok" and row["followed"] == [newer] and row["finding"]["finding_id"] == newer,
      "A16 superseded_by is followed and the successor's own row is matched")
check(snap.ts_key("2026-12-07T10:00:00.1Z") > snap.ts_key("2026-12-07T10:00:00Z"),
      "A17 a fractional second orders after the whole second (string order says the opposite)")
check(snap.ts_key("2026-12-07T11:00:00+01:00") == snap.ts_key("2026-12-07T10:00:00Z"),
      "A17 an offset spelling equals its UTC instant")
check(snap.ts_key("2026-12-07T10:00:00.123456789Z")[1] == 123456789 and snap.ts_key("yesterday") is None
      and snap.ts_key(None) is None and snap.ts_key("2026-12-07T10:00:00") is None,
      "A17 nanoseconds parse; a zoneless or non-timestamp value is None")
pick, sound = snap.newest([{"finding_id": "a", "created_at": "2026-12-07T10:00:00Z"},
                           {"finding_id": "b", "created_at": "2026-12-07T10:00:00.5Z"},
                           {"finding_id": "c", "created_at": "not a time"}])
check(pick["finding_id"] == "b" and not sound,
      "A17/B18 newest() picks the latest parsed created_at, and is not sound when another created_at does not parse")
pick, sound = snap.newest([{"finding_id": "a", "created_at": "2026-12-07T10:00:00Z"},
                           {"finding_id": "b", "created_at": "2026-12-07T10:00:00.5Z"}])
check(pick["finding_id"] == "b" and sound, "B18 newest() over rows whose created_at all parse is sound")
pick, sound = snap.newest([{"finding_id": "a", "created_at": "not a time"}])
check(pick["finding_id"] == "a" and sound, "B18 a single row is the newest, parsed or not")
pick, sound = snap.newest([{"finding_id": "a", "created_at": "x"}, {"finding_id": "b", "created_at": "y"}])
check(not sound, "A17 newest() over rows none of which parse is not sound")
check(snap.titled({"title": "DOSSIER overlord-tips — head"}, snap.TIPS_HEAD_PREFIX)
      and snap.titled({"title": "DOSSIER overlord-tips"}, snap.TIPS_HEAD_PREFIX)
      and not snap.titled({"title": "DOSSIER overlord-tipsy — other"}, snap.TIPS_HEAD_PREFIX)
      and snap.titled({"title": "DOSSIER-CONTRIB overlord-tips — 23"}, snap.TIPS_CONTRIB_PREFIX)
      and not snap.titled({"title": "DOSSIER-CONTRIB overlord-tips-other — 1"}, snap.TIPS_CONTRIB_PREFIX),
      "A17 a head or contribution title is the prefix, or the prefix and a space")

# ── citations: A2, A18 ──────────────────────────────────────────────────────


# coord's one 404 for a slug the by-slug and citations reads cannot resolve (coord-wur.rs work_unit_not_found),
# written out here rather than read from the procedure, so a procedure that changes it is caught.
COORD_404 = {"error": "no work-unit with that slug"}


class UnitCoord:
    def __init__(self, card_fails=lambda pair, n: False, deleted=(), alive=(), breaker=False, card_of=None,
                 more_citations=(), degraded=(), other_id=(), misrouted=(), gaps=None, cit_over=None):
        self.card_fails, self.deleted, self.alive, self.breaker = card_fails, set(deleted), set(alive), breaker
        self.card_of, self.more_citations = card_of, list(more_citations)
        # gaps: the evidence_gaps a slug's answer carries (coord always sends the list); cit_over: per slug, the
        # fields its citation carries over the measured false of an open PR's row
        self.gaps, self.cit_over = dict(gaps or {}), dict(cit_over or {})
        self.degraded, self.other_id, self.misrouted = set(degraded), set(other_id), set(misrouted)
        self.calls: dict = {}

    def get(self, path, params=None, door=None, final=None):
        parts = path.split("/")
        slug = urllib.parse.unquote(parts[3])
        if path.endswith("/citations"):
            if slug in self.deleted:
                return 404, dict(COORD_404)
            cits = [{"repo": "o/r", "pr_number": int(slug[1:]), "merged": False, "closed_unmerged": False,
                     **self.cit_over.get(slug, {})}]
            if slug == "u0":
                cits += [dict(c) for c in self.more_citations]
            answer = {"work_unit_id": "re-created" if slug in self.other_id else str(uuid.UUID(int=100 + int(slug[1:]))),
                      "citations": cits, "delivery": {"phases_declared": 2}}
            answer["delivery"]["evidence_gaps"] = list(self.gaps.get(slug, []))
            if slug in self.degraded:
                answer["merged_degraded_reason"] = {"column": "merge_commit_sha", "note": "degraded"}
            return 200, answer
        if slug in self.alive:
            return 200, {"work_unit": {"slug": slug}}
        return (404, {"error": "Not Found"}) if slug in self.misrouted else (404, dict(COORD_404))

    def tool(self, name, arguments):
        pair = (arguments["repo"], arguments["number"])
        n = self.calls[pair] = self.calls.get(pair, 0) + 1
        if self.card_fails(pair, n):
            return None, "http 503: down"
        if self.card_of is not None and (card := self.card_of(pair)) is not None:
            return {"repo": pair[0], "number": pair[1], **card}, None
        return {"repo": pair[0], "number": pair[1], "pr_state": "merged", "merged_at": "2026-12-01T00:00:00Z",
                "land_stamp": "terminal"}, None

    def reset_breaker(self, door):
        pass

    def breaker_open(self, door):
        return self.breaker


def units(n):
    return [{"slug": f"u{i}", "id": str(uuid.UUID(int=100 + i))} for i in range(n)]


def pop_rows(n=6):
    """Core rows that cover n walked units one row each, under the walked ids."""
    walked = units(n)
    return {"work-units": walked,
            "citations": [{"slug": u["slug"], "work_unit_id": u["id"], "state": "ok"} for u in walked],
            "verdicts": [{"slug": u["slug"], "work_unit_id": u["id"], "state": "ok"} for u in walked]}


# One coord build read before and after the reads: the coord_build a take records when no deploy lands mid-take.
BUILD_OK = {end: {"read_at": "2026-12-07T00:00:00Z", "build_sha": "c" * 40, "built_at": "2026-12-07T00:00:00Z",
                  "schema_version": 1} for end in ("before", "after")}


def state_with(files, rows=None, limit_units=0, build=BUILD_OK):
    return snap.snapshot_state(files, limit_units, pop_rows() if rows is None else rows, build)


def entry_of(src):
    return {"state": src.state, "unknown_rows": src.unknown_rows, "rows": len(src.rows), "path": "c.jsonl.gz",
            "reasons": src.reasons, **{f"detail_{k}": v for k, v in src.extra.items()}}


def reconciled_attempt(n, digest, **over):
    """An attempt whose two walks both served the n units hashing to digest, as an overview counted."""
    walk = {"pages": 1, "walked": n, "slugs_sha256": digest, "walk_error": None}
    return {"attempt": 1, "walks": [dict(walk), dict(walk)], "reconciled_with": "overview_before",
            "overview_before": {"row_count": n}, "overview_after": {"row_count": n}, **over}


def walked_entry(n):
    """A work-units entry that reconciled n walked units (units(n))."""
    digest = snap.slug_digest(units(n))
    return {"state": "ok", "reasons": [], "unknown_rows": 0, "rows": n, "path": "work-units.jsonl.gz",
            "detail_sample_pool": n, "detail_vet_state_unknown_rows": 0, "detail_slugs_sha256": digest,
            "detail_reconciliation": [reconciled_attempt(n, digest)]}


def files_with(**over):
    """Entries for a snapshot that IS complete (the control below proves it), each overridable."""
    files = {name: {"state": "ok", "unknown_rows": 0, "rows": 6, "path": f"{name}.jsonl.gz"} for name in snap.SOURCES}
    files["work-units"] = walked_entry(6)
    files["citations"].update(detail_distinct_prs=6, detail_pr_cards_unknown=0, detail_pr_cards_land_unknown=0,
                              detail_pr_cards_land_uncorroborated=0, detail_pr_cards_land_stale=0,
                              detail_pr_cards_land_misjudged=0,
                              detail_pr_cards_copies_differ=0, detail_units_merged_degraded=0,
                              detail_units_deleted=0, detail_card_breaker_open=False)
    files["verdicts"].update(detail_units_deleted=0)
    files["tips"].update(detail_sample_pool=6, detail_union_gaps=[], detail_chain_gap=None)
    files["reverts"] = snap.unread_entry("no door")
    files["h-build"] = snap.unread_entry(snap.H_BUILD_UNKNOWN, "none served")
    files.update(over)
    return files


def state_of(**over):
    return state_with(files_with(**over))


def cite(coord_, n=3):
    src, _ = snap.read_citations(coord_, units(n), 2, 2)
    return src


state, reasons = state_of()
check(state == "complete", f"T1 control: files_with() alone is a complete snapshot ({reasons[:2]})")
src = cite(UnitCoord(card_fails=lambda pair, n: True))
state, reasons = state_with(files_with(citations=entry_of(src)))
check(src.state == "UNKNOWN" and src.unknown_rows == 0 and state == "UNKNOWN"
      and any("3 cited PR cards UNKNOWN" in r for r in reasons),
      f"A2 every card UNKNOWN makes citations UNKNOWN and the snapshot UNKNOWN ({src.reasons[-1][:80]})")
src = cite(UnitCoord(card_fails=lambda pair, n: n == 1))
check(src.state == "ok" and src.extra["pr_cards_recovered_on_reread"] == 3 and src.extra["pr_cards_unknown"] == 0,
      "A2 cards that fail once are re-read and recovered")
src = cite(UnitCoord(card_fails=lambda pair, n: pair[1] == 0))
state, _ = state_with(files_with(citations=entry_of(src)))
check(src.state == "partial" and state == "complete", "A2 one of three cards UNKNOWN is partial, and the snapshot stays complete")
src = cite(UnitCoord(card_fails=lambda pair, n: pair[1] in (0, 1)))
state, _ = state_with(files_with(citations=entry_of(src)))
check(src.state == "UNKNOWN" and state == "UNKNOWN", "A2 two of three cards UNKNOWN (more than half) is UNKNOWN")
src = cite(UnitCoord(breaker=True))
state, reasons = state_with(files_with(citations=entry_of(src)))
check(src.state == "UNKNOWN" and state == "UNKNOWN" and any("breaker was open" in r for r in reasons),
      "A2 the card breaker open as the reads end is UNKNOWN")
forged = entry_of(cite(UnitCoord(card_fails=lambda pair, n: True)))
forged["state"] = "partial"
state, _ = state_with(files_with(citations=forged))
check(state == "UNKNOWN" and snap.core_short("citations", forged) is not None,
      "A2/B14 snapshot_state and core_whole apply the card rule themselves, so a manifest saying partial cannot pass")
src = cite(UnitCoord(deleted={"u1"}))
deleted_row = next(r for r in src.rows if r["slug"] == "u1")
state, _ = state_with(files_with(citations=entry_of(src)))
check(deleted_row["state"] == "deleted" and src.unknown_rows == 0 and src.state == "ok" and state == "complete"
      and src.extra["units_deleted"] == 1, "A18 a unit whose citations and own read both answer 404 is a deleted row")
src = cite(UnitCoord(deleted={"u1"}, alive={"u1"}))
check(next(r for r in src.rows if r["slug"] == "u1")["state"] == "UNKNOWN" and src.state == "partial",
      "A18 a citations 404 the unit's own read does not confirm stays UNKNOWN")
src = cite(UnitCoord(deleted={"u1"}, misrouted={"u1"}))
row1 = next(r for r in src.rows if r["slug"] == "u1")
check(row1["state"] == "UNKNOWN" and "not coord's not-found body" in row1["error"] and src.extra["units_deleted"] == 0,
      "T-3/PA-7 a citations 404 whose own read is a 404 with another body stays UNKNOWN, not deleted")
src = cite(UnitCoord(deleted={f"u{i}" for i in range(26)}), n=30)
check(src.state == "UNKNOWN" and src.extra["units_deleted"] == 26,
      "A18 more than 25 deletions is UNKNOWN: a misrouted door, not deletions")

# B3: merged_at is a reading only where coord's contract makes it one
check("superseded_land" in snap.PR_CARD_FIELDS, "B3 the card subset keeps superseded_land")
GSS = {"state": "landed", "successor_repo": "o/r", "successor_pr": 2, "merge_commit": "e" * 40}
kept = snap.card_subset({"repo": "o/r", "number": 1, "gate_side_successor": GSS, "not_a_card_field": 1})
check(kept.get("gate_side_successor") == GSS and "not_a_card_field" not in kept
      and snap.card_subset({"repo": "o/r", "number": 1}).get("gate_side_successor", "absent") is None,
      "R13 the card subset keeps coord's gate_side_successor verdict, null where coord did not compute it")
OTHER_TENANT = {"source": "owner_routed", "tenant_id": T2, "tenant_slug": "t2"}
check(snap.card_subset({"repo": "o/r", "number": 1, "acting_tenant": OTHER_TENANT}).get("acting_tenant") == OTHER_TENANT
      and snap.card_subset({"repo": "o/r", "number": 1}).get("acting_tenant", "absent") is None,
      "R13 the card subset keeps the acting_tenant coord answered the card in, null where the answer names none")
AT = "2026-12-01T00:00:00Z"
for label, card, want in (
        ("merged, no stamp", {"land_stamp": "none", "pr_state": "merged", "merged_at": None}, "UNKNOWN"),
        ("rebuilt from events, stamp none", {"land_stamp": "none", "pr_state": "merged", "merged_at": None,
                                             "reconstructed_from_events": True}, "UNKNOWN"),
        ("an undocumented land_stamp", {"land_stamp": None, "pr_state": "merged", "merged_at": AT}, "UNKNOWN"),
        ("superseded_head, merged_at null", {"land_stamp": "superseded_head", "pr_state": "open", "merged_at": None,
                                             "superseded_land": {"merged_at": "2026-11-01T00:00:00Z"}}, "UNKNOWN"),
        ("superseded_head with merged_at set", {"land_stamp": "superseded_head", "pr_state": "closed",
                                                "merged_at": AT}, "UNKNOWN"),
        ("terminal, closed, merged_at null", {"land_stamp": "terminal", "pr_state": "closed", "merged_at": None},
         "UNKNOWN"),
        ("terminal, merged, merged_at null", {"land_stamp": "terminal", "pr_state": "merged", "merged_at": None},
         "UNKNOWN"),
        ("terminal, closed, a stamp (a coord ff-land)", {"land_stamp": "terminal", "pr_state": "closed",
                                                         "merged_at": AT}, "reading"),
        ("current_head, merged_at null", {"land_stamp": "current_head", "pr_state": "open", "merged_at": None},
         "UNKNOWN"),
        ("current_head with a stamp", {"land_stamp": "current_head", "pr_state": "open", "merged_at": AT}, "reading"),
        ("none with merged_at set", {"land_stamp": "none", "pr_state": "merged", "merged_at": AT}, "UNKNOWN"),
        ("closed unmerged", {"land_stamp": "none", "pr_state": "closed", "merged_at": None, "confidence": "fresh"},
         "UNKNOWN"),
        ("open", {"land_stamp": "none", "pr_state": "open", "merged_at": None, "confidence": "fresh"}, "reading"),
        ("draft", {"land_stamp": "none", "pr_state": "draft", "merged_at": None, "confidence": "fresh"}, "reading"),
        ("terminal_uncorroborated with no stamp", {"land_stamp": "terminal_uncorroborated", "pr_state": "merged",
                                                   "merged_at": None}, "UNKNOWN"),
        ("terminal with a stamp", {"land_stamp": "terminal", "pr_state": "merged", "merged_at": AT}, "reading")):
    got, why = snap.land_time_state(card, False)
    check(got == want and (why is None) == (want == "reading"), f"B3 {label}: merged_at_state {got} ({why})")
got, why = snap.land_time_state({"land_stamp": "superseded_head", "pr_state": "open", "merged_at": None}, False)
check(why is not None and "not proof" in why and "superseded_land" in why,
      "PA-1 superseded_head's reason says it is not proof the current head did not land")
got, why = snap.land_time_state({"land_stamp": "terminal_uncorroborated", "pr_state": "merged",
                                 "merged_at": "2026-12-01T00:00:00Z"}, False)
check(got == "uncorroborated" and why is not None and "withholds confidence" in why,
      "R4/A2/E5 terminal_uncorroborated with a stamp is its own merged_at_state, uncorroborated, not a reading")
no_stamp = {"pr_state": "merged", "merged_at": None, "land_stamp": "none"}
src = cite(UnitCoord(card_of=lambda pair: no_stamp if pair[1] == 0 else None))
card0 = next(c for r in src.rows for c in r.get("citations", []) if c["pr_number"] == 0)["coord_pr"]
state, _ = state_with(files_with(citations=entry_of(src)))
check(src.state == "partial" and src.extra["pr_cards_land_unknown"] == 1 and card0["state"] == "ok"
      and card0["merged_at_state"] == "UNKNOWN" and "merged_at null" in card0["merged_at_state_reason"]
      and state == "complete", "B3 a merged card with no land time is counted, makes citations partial, and is marked")
src = cite(UnitCoord(card_of=lambda pair: no_stamp if pair[1] in (0, 1) else None))
check(src.state == "UNKNOWN", "B3 two of three cited PRs with no land time (more than half) is UNKNOWN")
src = cite(UnitCoord(card_of=lambda pair: no_stamp if pair[1] == 0 else None, card_fails=lambda pair, n: pair[1] == 1))
check(src.state == "UNKNOWN" and src.extra["pr_cards_unknown"] == 1 and src.extra["pr_cards_land_unknown"] == 1,
      "B3 an UNKNOWN card and a card with no land time count together toward the half")

# B9: a branch-only citation has no card, and its repo is cited; a malformed one is counted
src, repos = snap.read_citations(UnitCoord(more_citations=[{"repo": "o/b", "pr_number": None},
                                                           {"repo": None, "pr_number": "x"}]), units(3), 2, 2)
row0 = next(r for r in src.rows if r["slug"] == "u0")
kinds = [c["coord_pr"]["state"] for c in row0["citations"]]
state, _ = state_with(files_with(citations=entry_of(src)))
check(kinds == ["ok", "no_pr", "UNKNOWN"] and repos == ["o/b", "o/r"] and src.extra["citations_no_pr"] == 1
      and src.extra["citations_malformed"] == 1 and src.extra["distinct_prs"] == 3 and src.state == "partial"
      and state == "complete", f"B9 branch-only citation no_pr, its repo cited, a malformed one counted ({kinds}, {repos})")
check(snap.recount("citations", entry_of(src), src.rows) == [], "B9/B19 recount agrees with the counts take recorded")

# ── snapshot_state: A7, T1, T2, B7, B10, B19 ────────────────────────────────

state, reasons = state_of(tips={**files_with()["tips"], "detail_sample_pool": 3})
check(state == "UNKNOWN" and any("verify gate samples" in r and "holds 3 and 6" in r for r in reasons),
      "A7/T1 a tip pool of 3 is UNKNOWN, for the sample floor")
state, reasons = state_of(tips={**files_with()["tips"], "unknown_rows": 0, "rows": 6, "detail_sample_pool": 4})
check(state == "UNKNOWN" and any("holds 4 and 6" in r for r in reasons),
      "A7/B10/T1/E3 the floor counts distinct ok finding ids (4 in 6 rows, none UNKNOWN), not rows")
state, reasons = state_of(**{"work-units": walked_entry(4)})
check(state == "UNKNOWN" and any("holds 6 and 4" in r for r in reasons), "A7/T1 4 work-unit slugs is UNKNOWN, for the floor")
files = files_with()
del files["verdicts"]
state, reasons = state_with(files)
check(state == "UNKNOWN" and any("verdicts (no manifest entry)" in r for r in reasons),
      "T1 a missing core entry is UNKNOWN for that reason, not a KeyError")
files = files_with()
del files["slot-hours"], files["held-rows"], files["queue"]
state, reasons = state_with(files)
check(state == "complete",
      f"T2 5 of 10 other sources readable (reverts and h-build UNKNOWN, 3 missing) is half: complete ({reasons[:1]})")
del files["red-main"]
state, reasons = state_with(files)
check(state == "UNKNOWN" and any("only 4 of 10 other sources" in r for r in reasons),
      "T2 4 of 10 other sources readable is under half: UNKNOWN by the S0 stop rule")
legacy_files = {k: v for k, v in files_with().items() if k not in ("queue", "edges")}
del legacy_files["slot-hours"], legacy_files["held-rows"], legacy_files["red-main"]
state, reasons = snap.snapshot_state(legacy_files, 0, pop_rows(), BUILD_OK, snap.LEGACY_SCHEMA)
check(state == "UNKNOWN" and any("only 3 of 8 other sources" in r for r in reasons)
      and not any("queue" in r or "edges" in r for r in reasons),
      "T2/P3b a horizon-snapshot/8 manifest is judged by its own 8 other sources, with no queue or edges entry owed")
state, reasons = state_of(**{"slot-hours": {**files_with()["slot-hours"], "state": "partial", "reasons": 5}})
check(state == "complete" and any("not a list" in r for r in reasons), "B7 a reasons field that is not a list is reported, not iterated")
state, reasons = state_of(citations={**files_with()["citations"], "detail_units_deleted": 26})
check(state == "UNKNOWN" and any("misrouted" in r for r in reasons), "B19 snapshot_state applies the 25-deletion rule to citations")
verdicts_entry = dict(files_with()["verdicts"])
del verdicts_entry["detail_units_deleted"]
state, reasons = state_of(verdicts=verdicts_entry)
check(state == "UNKNOWN" and any("no count of deleted units" in r for r in reasons),
      "B19 a verdicts entry that does not count its deleted rows is not whole")
state, reasons = state_of(**{"work-units": {**files_with()["work-units"], "detail_reconciliation": [
    reconciled_attempt(5, snap.slug_digest(units(5)))]}})
check(state == "UNKNOWN" and any("no attempt reconciled the entry's 6 units" in r for r in reasons),
      "B19 a work-units entry whose reconciliation does not match its rows is not whole")
other_digest = snap.slug_digest([*units(5), {"slug": "u9"}])
state, reasons = state_of(**{"work-units": {**files_with()["work-units"], "detail_reconciliation": [
    reconciled_attempt(6, other_digest)]}})
check(state == "UNKNOWN" and any("not both exactly these 6" in r for r in reasons),
      "PA-3 an attempt that walked 6 other units than the entry's is not its reconciliation")
one_walk = reconciled_attempt(6, snap.slug_digest(units(6)))
one_walk["walks"] = one_walk["walks"][:1]
state, reasons = state_of(**{"work-units": {**files_with()["work-units"], "detail_reconciliation": [one_walk]}})
check(state == "UNKNOWN" and any("reconciling takes two" in r for r in reasons),
      "PA-3 an attempt recording one walk does not reconcile, whatever its count")
state, reasons = state_of(**{"work-units": {**files_with()["work-units"], "detail_slugs_sha256": other_digest}})
check(state == "UNKNOWN", "PA-3 an entry whose slug digest is not its attempts' is not whole")
check(any("slugs_sha256" in p for p in snap.recount("work-units", {**walked_entry(6), "detail_slugs_sha256": other_digest},
                                                    units(6))),
      "PA-3 recount checks the slug digest an entry records against its file")
units_entry = dict(files_with()["work-units"])
del units_entry["detail_reconciliation"]
state, _ = state_of(**{"work-units": units_entry})
check(state == "UNKNOWN", "B19 a work-units entry with no reconciliation attempts is not whole")
problems = snap.recount("verdicts", {"rows": 2, "unknown_rows": 0, "detail_units_deleted": 0},
                        [{"state": "deleted", "slug": "a"}, {"state": "ok", "slug": "b"}])
check(any("units_deleted 1 in the file" in p for p in problems), "B19 recount checks the deleted rows a verdicts entry counts")
same_id = str(uuid.UUID(int=77))
problems = snap.recount("tips", {"rows": 2, "unknown_rows": 0, "detail_sample_pool": 2},
                        [{"state": "ok", "finding": {"finding_id": same_id}, "requested_id": str(uuid.UUID(int=78))},
                         {"state": "ok", "finding": {"finding_id": same_id}, "requested_id": same_id}])
check(any("sample_pool 1 in the file" in p for p in problems), "B10 two rows superseded to one finding are one pool id")
check(snap.unread_entry("x")["rows"] is None and snap.unread_entry("x")["unknown_rows"] is None,
      "B13 an unread source's counts are null, never zero")

# ── end to end: a fake coord universe ───────────────────────────────────────


class Universe:
    """Six units citing one PR each, six tips on the head, a journal holding one at-cap id."""

    def __init__(self, n_tips=6):
        self.units = [{"id": str(uuid.UUID(int=100 + i)), "slug": f"u{i}", "authored_at": f"2026-12-0{i + 1}T00:00:00Z",
                       "created_at": f"2026-12-0{i + 1}T00:00:00.25Z"} for i in range(6)]
        self.tips = {str(uuid.UUID(int=i + 1)): {"finding_id": str(uuid.UUID(int=i + 1)), "title": f"tip {i}",
                                                 "created_at": f"2026-11-2{i}T00:00:00Z", "body": f"tip body {i}"}
                     for i in range(n_tips)}
        if n_tips:  # B1: line separators str.splitlines() would split on, inside one row
            first = self.tips[str(uuid.UUID(int=1))]
            first["body"] = "tip body 0 \u2028 and \u2029 and \u0085 \u2014 end"
            first["title"] = "tip 0 \u2028 title"
        self.head_refs: dict | None = None
        self.extra: dict = {}
        self.superseded: dict = {}
        self.deleted_after_walk: set = set()
        self.cards_fail = False
        self.intake_flaky: set = set()
        self.intake_calls: dict = {}
        self.vet_state_error: object = None
        self.unknown_kinds: object = []
        self.journal_count: object = 1
        self.builds = ["c" * 40]  # the build_sha /health serves on each read, the last one repeating (A2)
        self.health_reads = 0
        self.health_degraded: set = set()  # the /health reads (1-based) that answer 503 degraded (R12/A2)

    def coord_class(self):
        universe = self

        class FakeCoord:
            def __init__(self, cred, base=None):
                self.requests = 0
                self.retries = 0

            def get(self, path, params=None, door=None, final=None):
                self.requests += 1
                return universe.get(path, params or {})

            def tool(self, name, arguments):
                return universe.tool(name, arguments)

            def reset_breaker(self, door):
                pass

            def breaker_open(self, door):
                return False

            def breaker_report(self):
                return {}

        return FakeCoord

    def head(self):
        return {"finding_id": str(uuid.UUID(int=900)), "title": "DOSSIER overlord-tips — the head",
                "created_at": "2026-12-07T00:00:00.5Z",
                "artifact_refs": self.head_refs if self.head_refs is not None
                else {"evidence": {"findings": sorted(self.tips), "adjacent": []}}}

    def get(self, path, params):
        if path == "/health":
            self.health_reads += 1
            degraded = self.health_reads in self.health_degraded
            return (503 if degraded else 200), {
                "status": "degraded" if degraded else "ok",
                "build_sha": self.builds[min(self.health_reads, len(self.builds)) - 1],
                "built_at": "2026-12-07T00:00:00Z", "schema_version": 1}
        if path == "/coord/agent-work-units/overview":
            return 200, {"row_count": len(self.units)}
        if path == "/coord/agent-work-units":
            page = {"work_units": [dict(u) for u in self.units], "next_cursor": None}
            if self.vet_state_error is not None:
                page["vet_state_error"] = self.vet_state_error
            return 200, page
        if path.startswith("/coord/agent-work-units/"):
            rest = path[len("/coord/agent-work-units/"):]
            slug = urllib.parse.unquote(rest.split("/")[0])
            unit = next((u for u in self.units if u["slug"] == slug), None)
            if unit is None or slug in self.deleted_after_walk:
                return 404, dict(COORD_404)
            if rest.endswith("/citations"):
                return 200, {"work_unit_id": unit["id"],
                             "citations": [{"repo": "o/r", "pr_number": 100 + int(slug[1:].split()[0]), "merged": True}],
                             "delivery": {"phases_declared": 3, "evidence_gaps": []}}
            return 200, {"work_unit": unit, "recent_history": []}
        if path == "/coord/verification/verdicts":
            slug = params.get("work_unit_slug")
            if slug in self.deleted_after_walk or not any(u["slug"] == slug for u in self.units):
                return 404, {"error": "work_unit_not_found", "message": f"no work unit `{slug}` in your tenant"}
            unit = next(u for u in self.units if u["slug"] == slug)
            return 200, {"degraded": False, "work_unit_id": unit["id"], "standing": None, "verdicts": []}
        if path == "/coord/verification/metrics":
            return 200, {"window": "default", "n": 1}
        if path == "/coord/agent-findings":
            if "finding_id" in params:
                fid = params["finding_id"]
                if fid in self.superseded:
                    return 200, {"findings": [], "superseded_by": self.superseded[fid]}
                found = self.tips.get(fid) or self.extra.get(fid)
                return 200, {"findings": [found] if found else [], "superseded_by": None}
            if params.get("topic") == snap.TIPS_TOPIC:
                return 200, {"limit": 100, "findings": [self.head(), {"finding_id": str(uuid.UUID(int=901)),
                                                                      "title": "DOSSIER-CONTRIB overlord-tips — 1",
                                                                      "created_at": "2026-12-06T00:00:00Z",
                                                                      "artifact_refs": {"evidence": {"findings": []}}}]}
            if params.get("resource_keys") == snap.TIPS_RESOURCE_KEY:
                return 200, {"limit": 100, "findings": []}
            if params.get("topic") == snap.JOURNAL_TOPIC:
                held = [{"id": sorted(self.tips)[0], "class": "at_cap", "slug": "overlord-tips"}]
                counts = {} if self.journal_count is None else {"held_at_cap": self.journal_count}
                return 200, {"limit": 100,
                             "findings": [{"finding_id": str(uuid.UUID(int=902)), "title": "findings-steward cycle 1",
                                           "created_at": "2026-12-07T00:00:00Z",
                                           "artifact_refs": {"held": held, "counts": counts}}]}
        if path == "/coord/overlord/interventions":
            return 200, {"interventions": [{"intervention_id": 1, "history_truncated": False},
                                           {"intervention_id": 2, "history_truncated": False}], "total_matching": 2,
                         "truncated": False}
        if path == "/coord/alerts":
            return 200, {"alerts": [{"id": 1}], "total_count": 1, "unknown_kinds": self.unknown_kinds,
                         "next_cursor": None}
        if path == "/coord/launch-budget":
            n = self.intake_calls[params["repo"]] = self.intake_calls.get(params["repo"], 0) + 1
            if params["repo"] in self.intake_flaky and n == 1:
                return 200, {"repo_intake": {"verdict": "UNKNOWN", "reason": "read_timeout"}}
            return 200, {"repo_intake": {"verdict": "LAUNCH"}, "verdict": "LAUNCH"}
        if path == "/coord/session-runs/stats":
            return 200, {"window": "400d", "groups": []}
        if path == "/coord/verification/queue":
            return 200, self.queue_answer()
        return 404, {"error": f"unexpected {path}"}

    def queue_answer(self):
        """coord's verification queue over the six units: two selected, on one page (the last)."""
        items = [{"work_unit_id": u["id"], "slug": u["slug"], "first_ever_shipped_at": u["created_at"],
                  "selection": "random", "bucket": "S", "refuted_verdict_id": None, "claim": {"slug": u["slug"]}}
                 for u in self.units[:2]]
        return {"degraded": False, "generated_at": "2026-12-07T00:00:00Z",
                "window": {"days": 365, "from": "2025-12-07T00:00:00Z", "to": "2026-12-07T00:00:00Z"},
                "population_query_id": "q", "effective_rate_bp": 1000, "configured_rate_bp": 1000,
                "rate_source": "default", "surge_reason": None, "population": 6, "already_verdicted": 0,
                "selected_total": 2, "recheck_total": 0, "selected": items, "recheck": [], "limit": 100,
                "truncated": False, "next_cursor": None, "walk_complete": True, "selection_digest": "d" * 64,
                "claims_unreadable": {"count": 0, "first": []}, "not_a_claim": {"count": 0, "first": []}}

    def tool(self, name, arguments):
        if name == "coord_pr_status":
            if self.cards_fail:
                return None, "http 503: down"
            is_door = (arguments["repo"], arguments["number"]) == snap.REVERT_DOOR_PR
            return {"repo": arguments["repo"], "number": arguments["number"], "pr_state": "open" if is_door else "merged",
                    "merged_at": None if is_door else "2026-12-01T00:00:00Z",
                    "land_stamp": "none" if is_door else "terminal", "acting_tenant": ACTING}, None
        if name == "coord_check_gate_predicate":
            n = arguments["predicate"]["n"]
            return {"valid": True, "initial_verdict": "cleared" if n <= 1 else "open", "initial_verdict_reason": None,
                    "warnings": []}, None
        return None, f"unexpected tool {name}"


def take(universe, out, first=True, prev_dir=None, prev_root=None, date="2026-12-07", limit_units=0, phase=None):
    snap.Coord = universe.coord_class()
    TODAY[0] = date
    try:
        args = argparse.Namespace(out=out, first=first, prev_root=prev_root, prev_dir=prev_dir, prev_ref="HEAD",
                                  pinned_read=PINNED, date=date, workers=2, mcp_workers=2, min_credential_minutes=60,
                                  tenant=T1, limit_units=limit_units,
                                  phase=phase if phase is not None else (1 if first else 4),
                                  procedure_commit=EVALS_COMMIT, evals_root=EVALS,
                                  rules_root=RULES_ROOT, rules_ref="HEAD")
        rc, _, err = quiet(snap.cmd_take, args)
    finally:
        snap.Coord = RealCoord
    path = os.path.join(out, "manifest.json")
    return rc, (json.load(open(path)) if os.path.exists(path) else None), err


FIRST_ONTO_NONE = object()


def status(status_in, status_out, snapshot_dir, root=None, ref="HEAD", new_chain=False, replaces=FIRST_ONTO_NONE):
    """cmd_status in-process. A `new` run given no root reads NO_STATUS_ROOT, whose HEAD holds no STATUS.md: new stands
    for such a ref, and status reads --root to show it (R22/A1 gives root="" to run it with none). replaces is
    --replaces; left out, it is none for a snapshot that starts a chain (a first snapshot onto no chain, as most checks
    run) and absent for a chained one, and the checks of --replaces itself give it (None: absent)."""
    if status_in == "new" and root is None:
        root = NO_STATUS_ROOT
    if replaces is FIRST_ONTO_NONE:
        try:
            starts = json.load(open(os.path.join(snapshot_dir, "manifest.json"), encoding="utf-8")).get("prev") is None
        except (OSError, ValueError, AttributeError):
            starts = False
        replaces = "none" if starts else None
    return quiet(snap.cmd_status, argparse.Namespace(status_in=status_in, status_out=status_out,
                                                     snapshot_dir=snapshot_dir, root=root, ref=ref,
                                                     pinned_read=PINNED, new_chain=new_chain, replaces=replaces))


def git(repo, *a):
    """git with no config override of its own: isolate_git() is what keeps the box's config out, identity included,
    so R14/T-1's commit meets the hostile config's signing and hooks unless that isolation holds."""
    return subprocess.run(["git", "-C", repo, *a], check=True, capture_output=True, text=True).stdout.strip()


def new_repo(name, rooted=True):
    """A repository whose history holds the rules' commit, or, not `rooted` there, none: its first commit is a root."""
    repo = os.path.join(TMP, name)
    os.makedirs(os.path.join(repo, "ledgers/horizon/snapshots"))
    subprocess.run(["git", "init", "-q", "--template=", "--object-format=sha1", "-b", "main", repo], check=True)
    with open(os.path.join(repo, ".git", "objects", "info", "alternates"), "w", encoding="utf-8") as fh:
        fh.write(os.path.join(RULES_ROOT, ".git", "objects") + "\n")
    if rooted:
        git(repo, "update-ref", "refs/heads/main", RULES_COMMIT)
    return repo


# A checkout whose HEAD holds no STATUS.md: the ref `status --status-in new` stands for, and reads to show it. Its
# commit runs no hook (--no-verify): it is a fixture, and R14/T-1 is what checks the repositories a hook could refuse.
NO_STATUS_ROOT = new_repo("no-status")
git(NO_STATUS_ROOT, "commit", "-q", "--no-verify", "--allow-empty", "-m", "a ref that holds no STATUS.md")
# A checkout whose HEAD holds a directory where STATUS.md would be: pinned-read.sh answers MISSING_AT_REF for it, with
# type=tree, and new is refused there (R23/PA4).
TREE_STATUS_ROOT = new_repo("tree-status")
os.makedirs(os.path.join(TREE_STATUS_ROOT, "ledgers/horizon/STATUS.md"))
with open(os.path.join(TREE_STATUS_ROOT, "ledgers/horizon/STATUS.md/a"), "w", encoding="utf-8") as fh:
    fh.write("a file under a directory named STATUS.md\n")
git(TREE_STATUS_ROOT, "add", "-A")
git(TREE_STATUS_ROOT, "commit", "-q", "--no-verify", "-m", "a ref that holds STATUS.md as a directory")


def publish(repo, snap_dir, date, status_file, script=SCRIPT, message="publish"):
    dest = os.path.join(repo, "ledgers/horizon/snapshots", date)
    if os.path.exists(dest):
        shutil.rmtree(dest)
    shutil.copytree(snap_dir, dest)
    shutil.copy(status_file, os.path.join(repo, "ledgers/horizon/STATUS.md"))
    shutil.copy(script, os.path.join(repo, "ledgers/horizon/snapshot.py"))
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)


# R14/T-1: the suite's git reads no config but the repository's own, so a box whose global or system config signs
# commits and installs hooks runs it all the same. HOME names a global config, and GIT_CONFIG_SYSTEM a system config,
# each of which would fail every commit (R16/A-5: a box with no system config of its own exercises the system half
# only through the planted one), and the commit must land. R17/PA-1 and PA-2: git also reads files that are no config
# entry, the per-user excludes and attributes ($XDG_CONFIG_HOME/git/, else ~/.config/git/), so both places hold an
# ignore of *.gz, which would keep a snapshot's files out of `git add -A`, and attributes that would rewrite a CRLF
# file's blob; a commit is made under each, and every file must land byte for byte. No variable points the system
# attributes file elsewhere, so GIT_ATTR_NOSYSTEM is checked set. R18/A4 and A9: under the suite's own SHA-256 default
# and hostile default template, a repo new_repo makes is SHA-1 and starts with no hook.
hostile_home = os.path.join(TMP, "hostile-home")
hostile_hooks = os.path.join(hostile_home, "hooks")
os.makedirs(hostile_hooks)
with open(os.path.join(hostile_hooks, "pre-commit"), "w") as fh:
    fh.write("#!/bin/sh\nexit 1\n")
os.chmod(os.path.join(hostile_hooks, "pre-commit"), 0o755)
with open(os.path.join(hostile_home, ".gitconfig"), "w") as fh:
    fh.write(f"[commit]\n\tgpgsign = true\n[gpg]\n\tprogram = /bin/false\n[core]\n\thooksPath = {hostile_hooks}\n"
             f"[init]\n\ttemplateDir = {hostile_home}\n")
hostile_system = os.path.join(TMP, "hostile-system.gitconfig")
with open(hostile_system, "w") as fh:
    fh.write(f"[commit]\n\tgpgsign = true\n[gpg]\n\tprogram = /bin/false\n[core]\n\thooksPath = {hostile_hooks}\n")
hostile_xdg = os.path.join(TMP, "hostile-xdg")
for base in (os.path.join(hostile_home, ".config"), hostile_xdg):
    os.makedirs(os.path.join(base, "git"))
    with open(os.path.join(base, "git", "ignore"), "w") as fh:
        fh.write("*.gz\n")
    with open(os.path.join(base, "git", "attributes"), "w") as fh:
        fh.write("* text=auto eol=crlf\n")
ISO_FILES = {"x.jsonl.gz": gzip.compress(b'{"x": 1}\n', mtime=0), "STATUS.md": b"line one\r\nline two\r\n"}
ISO_ARMS = (("~/.config/git", None), ("$XDG_CONFIG_HOME/git", hostile_xdg))
saved_env = {key: os.environ.get(key) for key in ("HOME", "XDG_CONFIG_HOME", "GIT_CONFIG_SYSTEM")}
iso_results, iso_hooks, iso_formats = [], [], []
os.environ["HOME"] = hostile_home
os.environ["GIT_CONFIG_SYSTEM"] = hostile_system
try:
    for arm, xdg in ISO_ARMS:
        if xdg is None:
            os.environ.pop("XDG_CONFIG_HOME", None)
        else:
            os.environ["XDG_CONFIG_HOME"] = xdg
        iso_repo = new_repo("git-isolation-" + ("xdg" if xdg else "home"))
        for name, data in ISO_FILES.items():
            with open(os.path.join(iso_repo, name), "wb") as fh:
                fh.write(data)
        git(iso_repo, "add", "-A")
        try:
            git(iso_repo, "commit", "-q", "-m", "x")
            kept = [name for name, data in ISO_FILES.items()
                    if subprocess.run(["git", "-C", iso_repo, "cat-file", "blob", f"HEAD:{name}"],
                                      capture_output=True).stdout == data]
            iso_results.append(f"{arm}: landed, {len(kept)} of {len(ISO_FILES)} files byte for byte")
        except subprocess.CalledProcessError as exc:
            iso_results.append(f"{arm}: refused (exit {exc.returncode}: {str(exc.stderr).strip()[:120]})")
        hooks_dir = os.path.join(iso_repo, ".git", "hooks")
        iso_hooks += sorted(os.listdir(hooks_dir)) if os.path.isdir(hooks_dir) else []
        iso_formats.append(git(iso_repo, "rev-parse", "--show-object-format"))
    iso_scopes = subprocess.run(["git", "-C", iso_repo, "config", "--list", "--show-scope"], check=True,
                                capture_output=True, text=True).stdout.splitlines()
    iso_attr_nosystem = os.environ.get("GIT_ATTR_NOSYSTEM")
finally:
    for key, value in saved_env.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
iso_command = sorted(line for line in iso_scopes if not line.startswith("local\t"))
check(iso_results == [f"{arm}: landed, {len(ISO_FILES)} of {len(ISO_FILES)} files byte for byte" for arm, _ in ISO_ARMS]
      and iso_scopes and iso_command == [f"command\tcore.attributesfile={os.devnull}",
                                         f"command\tcore.excludesfile={os.devnull}"]
      and iso_attr_nosystem == "1" and iso_hooks == [] and iso_formats == ["sha1"] * len(ISO_ARMS),
      f"R14/T-1 under a global and a system config that sign with /bin/false and run a failing pre-commit hook, and "
      f"per-user excludes and attributes (under ~/.config/git and under $XDG_CONFIG_HOME/git) that ignore *.gz and "
      f"rewrite line endings, the suite's commit lands with every file byte for byte, its git reads only the "
      f"repository's own config and the suite's two command-scope settings, the system attributes are dropped, and "
      f"its repos, under a SHA-256 default and a default template with a failing hook, are SHA-1 and start with no "
      f"hook ({iso_results}; {[line.split(chr(9))[0] for line in iso_scopes]}; "
      f"GIT_ATTR_NOSYSTEM={iso_attr_nosystem}; {iso_hooks}; {iso_formats})")


def verify(universe, repo, date="2026-12-07", pinned=PINNED, evals_root=EVALS):
    snap.Coord = universe.coord_class()
    try:
        rc, out, _ = quiet(snap.cmd_verify, argparse.Namespace(root=repo, date=date, ref="HEAD", pinned_read=pinned,
                                                               evals_root=evals_root))
    finally:
        snap.Coord = RealCoord
    return rc, out.splitlines()


def status_text(*manifest_paths):
    """A STATUS.md chaining these manifests in order (hand-built for tamper tests)."""
    lines = snap.STATUS_HEADER.splitlines()
    prev = "none"
    for path in manifest_paths:
        data = open(path, "rb").read()
        manifest = json.loads(data)
        lines.append(f"snapshot: {manifest['date']} manifest={snap.sha256(data)} prev={prev} "
                     f"rows={snap.total_rows(manifest['files'])}")
        prev = snap.sha256(data)
    lines.append(f"chain: {len(manifest_paths)} snapshots, verified 2026-12-08T00:00:00.000000Z")
    return "\n".join(lines) + "\n"


def write(path, text):
    with open(path, "w") as fh:
        fh.write(text)
    return path


def rewrite_manifest(src_dir, dest_dir, change):
    shutil.copytree(src_dir, dest_dir)
    path = os.path.join(dest_dir, "manifest.json")
    manifest = json.load(open(path))
    change(manifest)
    with open(path, "wb") as fh:
        fh.write((json.dumps(manifest, sort_keys=True, indent=2) + "\n").encode())
    return path


write_token(fake_jwt(tenant_id=T1, device_id=D1))
world = Universe()
s1 = os.path.join(TMP, "s1", "2026-12-07")
rc, m1, err = take(world, s1)
check(rc == 0 and m1["state"] == "complete" and m1["prev"] is None and m1["files"]["tips"]["rows"] == 6
      and m1["files"]["held-rows"]["state"] == "ok" and m1["requests"]["breakers_open"] == {},
      f"e2e take: complete, prev null, 6 tips, held-rows ok (exit {rc}; {m1 and m1['state_reasons'][:2]})")
check(m1 is not None and m1.get("coord_build", {}).get("before", {}).get("build_sha") == "c" * 40
      and m1["coord_build"].get("after", {}).get("build_sha") == "c" * 40 and world.health_reads == 2
      and not any("coord's build" in r for r in m1["state_reasons"])
      and all(m1["coord_build"][end].get("http_status") == 200 and m1["coord_build"][end].get("health") == "ok"
              for end in ("before", "after")),
      "R11/A2 e2e take: the manifest names the coord build /health served before and after the reads, one build, "
      "with each read's HTTP status and /health's own status")
e2e_cards = [c.get("coord_pr")
             for line in gzip.decompress(open(os.path.join(s1, m1["files"]["citations"]["path"]), "rb").read())
             .decode("utf-8").split("\n") if line.strip()
             for c in json.loads(line).get("citations") or []]
e2e_ok = [c for c in e2e_cards if isinstance(c, dict) and c.get("state") == "ok"]
check(len(e2e_ok) > 0 and all(c.get("acting_tenant") == ACTING for c in e2e_ok),
      f"R13 e2e take: each card read keeps the acting_tenant its answer named ({len(e2e_ok)} cards)")
world_b = Universe()
world_b.builds = ["c" * 40, "d" * 40]
rc_b, m_b, err_b = take(world_b, os.path.join(TMP, "sb", "2026-12-07"))
check(rc_b == 0 and m_b["state"] == "complete" and m_b["coord_build"]["after"]["build_sha"] == "d" * 40
      and any("changed during the take" in r and "cccccccccccc before" in r for r in m_b["state_reasons"]),
      f"R11/A2 e2e take: a build that changed during the take is a state reason, and the snapshot stays complete "
      f"({rc_b}; {err_b.strip()[-160:]})")
rc, out, err = status("new", os.path.join(TMP, "STATUS.1.md"), s1)
check(rc == 0 and out.startswith("snapshot: 2026-12-07 manifest="), f"e2e status new: exit 0 ({err.strip()[:200]})")
check("\r" not in open(os.path.join(TMP, "STATUS.1.md"), encoding="utf-8", newline="").read(),
      "R4/D1 status writes STATUS.md with \\n line ends alone")
repo = new_repo("dev-notes")
publish(repo, s1, "2026-12-07", os.path.join(TMP, "STATUS.1.md"))


def legacy(src_dir, dest_dir, prev=None):
    """A horizon-snapshot/8 copy of a snapshot this procedure took: the snapshots qontinui-dev-notes'
    ledgers/horizon/snapshot.py took before the procedure moved, which hold no queue or edges entry and record their
    procedure by path and sha256 alone (verify reads it off qontinui-dev-notes at the commit that added the manifest).
    The state and its reasons are recomputed by the legacy rules, and `prev` names the previous legacy manifest's
    sha256 (else the source's prev is kept). Returns the manifest's path."""
    shutil.copytree(src_dir, dest_dir)
    path = os.path.join(dest_dir, "manifest.json")
    manifest = json.load(open(path, encoding="utf-8"))
    for name in ("queue", "edges"):
        entry = manifest["files"].pop(name)
        if entry.get("path"):
            os.remove(os.path.join(dest_dir, entry["path"]))
    manifest["schema"] = snap.LEGACY_SCHEMA
    del manifest["redaction"]  # no snapshot of that schema was redacted
    manifest["procedure"] = {"path": snap.LEGACY_PROCEDURE_PATH, "sha256": snap.sha256(open(SCRIPT, "rb").read())}
    manifest.pop("plan_library_api", None)
    manifest["requests"].pop("plan_library_api", None)
    for column in ("queue", "successor"):
        manifest["columns"].pop(column, None)
    manifest["sources_readable"].update(
        others=len(snap.LEGACY_OTHER_SOURCES),
        others_readable=sum(1 for n in snap.LEGACY_OTHER_SOURCES
                            if manifest["files"][n].get("state") in ("ok", "partial")))
    if prev is not None:
        manifest["prev"] = prev
    results, decoded = snap.check_entries(manifest["files"], lambda rel: open(os.path.join(dest_dir, rel), "rb").read(),
                                          snap.LEGACY_SCHEMA)
    manifest["state"], manifest["state_reasons"] = snap.snapshot_state(
        manifest["files"], manifest["limit_units"], decoded, manifest["coord_build"], snap.LEGACY_SCHEMA)
    with open(path, "wb") as fh:
        fh.write((json.dumps(manifest, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    return path


# The legacy copy of the first snapshot, and the STATUS.md that names it: the checks of how verify reads a
# horizon-snapshot/8 snapshot's procedure (off qontinui-dev-notes, at the commit that added its manifest) run on it.
s1L = os.path.join(TMP, "s1L", "2026-12-07")
s1L_manifest = legacy(s1, s1L)
write(os.path.join(TMP, "STATUS.1L.md"), status_text(s1L_manifest))
legacy_repo = new_repo("legacy-repo")
publish(legacy_repo, s1L, "2026-12-07", os.path.join(TMP, "STATUS.1L.md"))
rc, lines = verify(world, legacy_repo)
check(rc == 0 and json.load(open(s1L_manifest))["state"] == "complete"
      and any(line.startswith("PASS snapshot.py at") for line in lines),
      f"P3b/legacy a horizon-snapshot/8 snapshot still verifies: its procedure is read off qontinui-dev-notes at the "
      f"commit that added its manifest (exit {rc}; {[x for x in lines if not x.startswith('PASS')][:2]})")
rc, _, err = status("new", os.path.join(TMP, "STATUS.1L.out.md"), s1L)
check(rc == 2 and f"'{snap.LEGACY_SCHEMA}'" in err,
      "P3b/legacy status refuses a horizon-snapshot/8 snapshot: it adds the line of one this procedure took")
dirs_l, why_l = snap.fetch_prev(legacy_repo, "HEAD", PINNED, tempfile.mkdtemp(dir=TMP))
prev_l = snap.load_prev(dirs_l) if dirs_l else None
check(prev_l is not None and len(prev_l.ids) == 6,
      f"P3b/legacy take chains onto a published horizon-snapshot/8 snapshot ({why_l})")

# P3b: a horizon-snapshot/9 manifest names the evaluator repo's commit and path, and verify reads the procedure there
m1_proc = m1["procedure"]
check(m1["schema"] == snap.SCHEMA and m1_proc == {"repo": snap.EVALS_REPO, "commit": EVALS_COMMIT,
                                                  "path": snap.PROCEDURE_PATH,
                                                  "sha256": snap.sha256(open(SCRIPT, "rb").read())},
      f"P3b take records the procedure's repo, commit, path and sha256 ({m1_proc})")
rc, lines = verify(world, repo)
check(rc == 0 and any(line.startswith(f"PASS procedure {snap.EVALS_REPO} {snap.PROCEDURE_PATH} at {EVALS_COMMIT[:12]}")
                      for line in lines)
      and not any(line.startswith("PASS snapshot.py at") for line in lines),
      f"P3b verify reads a horizon-snapshot/9 snapshot's procedure at the evaluator commit its manifest names, not off "
      f"qontinui-dev-notes (exit {rc}; {[x for x in lines if not x.startswith('PASS')][:2]})")
rc, lines = verify(world, repo, evals_root=None)
check(rc == 2 and any(line.startswith("UNREADABLE the snapshot was taken by") and "--evals-root" in line
                      for line in lines),
      f"P3b verify without --evals-root leaves a horizon-snapshot/9 snapshot's procedure unread: UNREADABLE (exit {rc})")
evals_other, evals_other_commit = evals_repo("evals-other", write(os.path.join(TMP, "snapshot-other.py"),
                                                                  open(SCRIPT).read() + "\n# other\n"))
rc, lines = verify(world, repo, evals_root=evals_other)
check(rc == 2 and any(line.startswith("UNREADABLE") and EVALS_COMMIT in line for line in lines),
      f"P3b an evals checkout that does not hold the recorded commit is UNREADABLE, never a read of its HEAD (exit {rc})")
moved_repo = new_repo("moved-procedure")
moved_dir = os.path.join(TMP, "moved", "2026-12-07")
moved_path = rewrite_manifest(s1, moved_dir, lambda m: m["procedure"].update(commit=evals_other_commit))
publish(moved_repo, moved_dir, "2026-12-07", write(os.path.join(TMP, "STATUS.moved.md"), status_text(moved_path)))
rc, lines = verify(world, moved_repo, evals_root=evals_other)
check(rc == 1 and any(line.startswith(f"FAIL procedure {snap.EVALS_REPO}") for line in lines),
      f"P3b a manifest whose commit holds other procedure bytes than its sha256 FAILs (exit {rc})")
for label_p, change_p, needle_p in (
        ("another repo", lambda m: m["procedure"].update(repo="o/other"), "repo 'o/other'"),
        ("the legacy path", lambda m: m["procedure"].update(path=snap.LEGACY_PROCEDURE_PATH), "path"),
        ("a short commit", lambda m: m["procedure"].update(commit=EVALS_COMMIT[:12]), "commit"),
        ("no commit", lambda m: m["procedure"].pop("commit"), "commit 'None'")):
    bad_p = os.path.join(TMP, "badproc-" + label_p.replace(" ", "-"), "2026-12-07")
    bad_path = rewrite_manifest(s1, bad_p, change_p)
    rc_s, _, err_s = status("new", os.path.join(TMP, "STATUS.badproc.md"), bad_p)
    bad_repo_p = new_repo("badproc-repo-" + label_p.replace(" ", "-"))
    publish(bad_repo_p, bad_p, "2026-12-07", write(os.path.join(TMP, "STATUS.badproc.v.md"), status_text(bad_path)))
    rc_v, lines_v = verify(world, bad_repo_p)
    check(rc_s == 2 and needle_p in err_s and rc_v == 1 and any(line.startswith("FAIL the manifest's procedure names")
                                                                for line in lines_v),
          f"P3b a procedure field naming {label_p} is refused by status and FAILs verify ({rc_s}, {rc_v})")

# R22/A1: --status-in new stands for a ref that holds no STATUS.md, and status reads the ref to show it. It refuses new
# with no --root, at a ref that holds STATUS.md (new would drop its lines, and a push based on its blob would pass),
# at a ref that does not resolve, and when the read does not answer (a pinned-read.sh that answers UNKNOWN to cat).
unknown_cat = os.path.join(TMP, "unknown-cat.sh")
with open(unknown_cat, "w", encoding="utf-8") as fh:
    fh.write(f'#!/usr/bin/env bash\nfor a in "$@"; do [ "$a" = cat ] && exit 2; done\nexec bash {shlex.quote(PINNED)} "$@"\n')
new_outs = {arm: os.path.join(TMP, f"STATUS.new{i}.md") for i, arm in enumerate(
    ("no root", "a ref that holds STATUS.md", "a ref that does not resolve", "a read that answers UNKNOWN",
     "a ref that holds STATUS.md as a directory"))}
new_arms = {
    "no root": status("new", new_outs["no root"], s1, root=""),
    "a ref that holds STATUS.md": status("new", new_outs["a ref that holds STATUS.md"], s1, root=repo),
    "a ref that does not resolve": status("new", new_outs["a ref that does not resolve"], s1, ref="refs/heads/absent"),
    "a read that answers UNKNOWN": quiet(snap.cmd_status, argparse.Namespace(
        status_in="new", status_out=new_outs["a read that answers UNKNOWN"], snapshot_dir=s1, root=NO_STATUS_ROOT,
        ref="HEAD", pinned_read=unknown_cat, new_chain=False, replaces=None)),
    "a ref that holds STATUS.md as a directory": status("new", new_outs["a ref that holds STATUS.md as a directory"],
                                                         s1, root=TREE_STATUS_ROOT),
}
new_wants = {"no root": "give --root", "a ref that holds STATUS.md": "holds ledgers/horizon/STATUS.md: run status on",
             "a ref that does not resolve": "did not resolve", "a read that answers UNKNOWN": "is UNKNOWN",
             "a ref that holds STATUS.md as a directory": "as a tree, not a file"}
new_off = {arm: (rc_n, err_n.strip()[-160:]) for arm, (rc_n, _, err_n) in new_arms.items()
           if rc_n != 2 or new_wants[arm] not in err_n
           or os.path.exists(new_outs[arm])}
rc_ok, out_ok, err_ok = status("new", os.path.join(TMP, "STATUS.ok.md"), s1)
check(new_off == {} and rc_ok == 0 and out_ok.startswith("snapshot: 2026-12-07 "),
      f"R22/A1 status --status-in new reads --root at --ref: it refuses with no root, at a ref that holds STATUS.md, "
      f"at one that does not resolve, when the read answers UNKNOWN and at a ref holding a directory there (R23/PA4), "
      f"writing nothing, and starts the file at a ref "
      f"the read shows holds none ({new_off}; {rc_ok}: {err_ok.strip()[-120:]})")
rc, lines = verify(world, repo)
E2E_VERIFY = (rc, lines)  # kept under SNAPTEST_KEEP as verify-e2e.out, the real run verify_text.py's test reads
passes = [line for line in lines if line.startswith("PASS")]
check(rc == 0 and sum(line.startswith("PASS tip ") for line in lines) == 5
      and sum(line.startswith("PASS unit ") for line in lines) == 5 and not any(line.startswith(("FAIL", "UNREADABLE"))
                                                                                for line in lines),
      f"e2e verify: exit 0, 5 tips and 5 units re-read ({rc}; {[x for x in lines if not x.startswith('PASS')][:4]})")
check(any("recomputed from its entries and files: complete" in line for line in passes)
      and any(line.startswith("PASS citations: 6 rows; the counts") for line in passes),
      "A1 verify recomputes the state and each entry's counts")
check(f"PASS coord build: /health named {'c' * 40} before the reads and after them; it names the build of the "
      "replica that answered, so this samples the build serving the take and does not prove that no other build "
      "served a read" in lines
      and any(line.startswith("PASS manifest state_reasons are the ") for line in lines),
      "N10-2/R12-A1 verify names the build /health named before and after the reads, says that it samples the build "
      "serving the take, and checks the manifest's state_reasons")

# R12/A2: a degraded /health (503) still names the answering process's build: the take records it as a read, with
# no state reason, and verify's build line says /health answered degraded
world_d = Universe()
world_d.health_degraded = {1}
sd_dir = os.path.join(TMP, "sd", "2026-12-07")
rc_d, m_d, err_d = take(world_d, sd_dir)
before_d = (m_d or {}).get("coord_build", {}).get("before", {})
check(rc_d == 0 and m_d["state"] == "complete" and before_d.get("http_status") == 503
      and before_d.get("health") == "degraded" and before_d.get("build_sha") == "c" * 40 and "error" not in before_d
      and not any("coord's build" in r for r in m_d["state_reasons"]),
      f"R12/A2 e2e take: a degraded /health (503) that names a build is a read of that build, no state reason "
      f"(exit {rc_d}; {before_d})")
rc_ds, _, err_ds = status("new", os.path.join(TMP, "STATUS.sd.md"), sd_dir)
sd_repo = new_repo("dev-notes-sd")
publish(sd_repo, sd_dir, "2026-12-07", os.path.join(TMP, "STATUS.sd.md"))
rc_dv, lines_d = verify(world_d, sd_repo)
check(rc_ds == 0 and rc_dv == 0
      and any(line.startswith(f"PASS coord build: /health named {'c' * 40} before the reads and after them")
              and line.endswith("; /health answered degraded before the reads, naming its build") for line in lines_d),
      f"R12/A2 status accepts, and verify's build line names, a degraded /health that named the build ({rc_ds}, "
      f"{rc_dv}; {err_ds.strip()[:160]}; {[x for x in lines_d if 'build' in x][:1]})")

# N10-2: the state_reasons a manifest states are the reasons its entries, files and coord_build give: a build that
# changed during the take is stated, and status and verify refuse a manifest that leaves it out or adds one
sb_dir = os.path.join(TMP, "sb", "2026-12-07")
rc, _, err = status("new", os.path.join(TMP, "STATUS.sb.md"), sb_dir)
check(rc == 0, f"N10-2 status accepts a manifest whose state_reasons state the build change ({err.strip()[:200]})")
sb_repo = new_repo("dev-notes-sb")
publish(sb_repo, sb_dir, "2026-12-07", os.path.join(TMP, "STATUS.sb.md"))
rc, lines = verify(world_b, sb_repo)
check(rc == 0 and any(line.startswith("PASS coord build: coord's build changed during the take: /health named "
                                      "cccccccccccc before the reads and dddddddddddd after them, so its rows may "
                                      "come from either build")
                      and line.endswith("(stated among the state_reasons)") for line in lines),
      f"N10-2 verify names a build change the manifest states, and passes it ({rc}; "
      f"{[x for x in lines if 'build' in x][:2]})")
for label_sr, change_sr, needle_sr in (
        ("leave out the build change", lambda m: m.update(state_reasons=[r for r in m["state_reasons"]
                                                                         if "changed during the take" not in r]),
         "left out: \"coord's build changed during the take"),
        ("add a reason no input gives", lambda m: m["state_reasons"].append("a reason no input gives"),
         "not given by them: 'a reason no input gives'"),
        ("are not a list", lambda m: m.update(state_reasons="see the entries"), "manifest state_reasons is str"),
        ("repeat a reason", lambda m: m["state_reasons"].append(m["state_reasons"][0]),
         "the same reasons in another order or count"),
        ("reorder the reasons", lambda m: m.update(state_reasons=m["state_reasons"][1:] + m["state_reasons"][:1]),
         "the same reasons in another order or count")):
    dir_sr = os.path.join(TMP, "sr-" + label_sr.replace(" ", "-"), "2026-12-07")
    path_sr = rewrite_manifest(sb_dir, dir_sr, change_sr)
    out_sr = os.path.join(TMP, f"STATUS.sr-{label_sr.replace(' ', '-')}.md")
    rc_s, _, err_s = status("new", out_sr, dir_sr)
    repo_sr = new_repo("dev-notes-sr-" + label_sr.replace(" ", "-"))
    publish(repo_sr, dir_sr, "2026-12-07", write(out_sr + ".v", status_text(path_sr)))
    rc_v, lines_sr = verify(world_b, repo_sr)
    fails_sr = [x for x in lines_sr if x.startswith("FAIL")]
    check(rc_s == 2 and needle_sr in err_s and not os.path.exists(out_sr)
          and rc_v == 1 and any(x.startswith("FAIL manifest state_reasons") and needle_sr in x for x in fails_sr)
          and (label_sr != "leave out the build change"
               or any(x.startswith("FAIL coord build: coord's build changed during the take") for x in fails_sr)),
          f"N10-2 status and verify refuse a manifest whose state_reasons {label_sr} ({rc_s}, {rc_v}; "
          f"{err_s.strip()[-160:]}; {[x[:120] for x in fails_sr][:3]})")

# A9: a sampled tip superseded since, and a sampled unit deleted since: each is a NOTE and is replaced
manifest_sha = snap.sha256(open(os.path.join(s1, "manifest.json"), "rb").read())
order = snap.stable_sample(sorted(world.tips), len(world.tips), manifest_sha)
world.superseded[order[0]] = str(uuid.UUID(int=500))
world.extra[str(uuid.UUID(int=500))] = {"finding_id": str(uuid.UUID(int=500)), "created_at": "x", "body": "y"}
unit_order = snap.stable_sample(sorted(u["slug"] for u in world.units), 6, manifest_sha)
world.deleted_after_walk.add(unit_order[0])
rc, lines = verify(world, repo)
check(rc == 0 and sum(line.startswith("NOTE tip ") for line in lines) == 1
      and sum(line.startswith("PASS tip ") for line in lines) == 5
      and sum(line.startswith("NOTE unit ") for line in lines) == 1
      and sum(line.startswith("PASS unit ") for line in lines) == 5,
      f"A9 a superseded tip and a deleted unit are NOTEs, replaced by the next in order (exit {rc})")
world.superseded.clear()

# T8-1: verify FAILs a sampled tip coord now serves with another body or created_at
tip_t8 = world.tips[order[0]]
for field_t8, value_t8, needle_t8 in (("body", "an edited body", "body sha256 DIFFER"),
                                      ("created_at", "2026-11-29T23:59:59Z", "created_at DIFFER")):
    saved_t8 = tip_t8[field_t8]
    tip_t8[field_t8] = value_t8
    try:
        rc, lines = verify(world, repo)
    finally:
        tip_t8[field_t8] = saved_t8
    check(rc == 1 and any(line.startswith(f"FAIL tip {order[0]}") and needle_t8 in line for line in lines),
          f"T8-1 verify FAILs a sampled tip whose {field_t8} coord now serves differently (exit {rc})")
world.deleted_after_walk.clear()

# A6: the tips file unreadable at the ref is UNREADABLE (exit 2), never a FAIL
wrap = write(os.path.join(TMP, "pr-wrap.sh"), "#!/usr/bin/env bash\nfor a in \"$@\"; do case \"$a\" in *tips.jsonl.gz) exit 2;; "
             f"esac; done\nexec bash {shlex.quote(PINNED)} \"$@\"\n")
rc, lines = verify(world, repo, pinned=wrap)
check(rc == 2 and not any(line.startswith("FAIL") for line in lines),
      f"A6 an unreadable tips file exits 2 with no FAIL line ({[x for x in lines if not x.startswith('PASS')][:3]})")

# A1: a manifest saying complete whose citations entry is UNKNOWN; a no-path entry saying ok
for label, change, needle in (
        ("its citations and verdicts entries UNKNOWN", lambda m: m["files"].update(
            citations=snap.unread_entry("hand-made"), verdicts=snap.unread_entry("hand-made")), "recomputed"),
        ("a no-path entry with state ok", lambda m: m["files"]["slot-hours"].update(path=None, state="ok"),
         "only an UNKNOWN source may have no file"),
        ("zero rows on a no-file entry", lambda m: m["files"]["reverts"].update(rows=0, unknown_rows=0),
         "a source with no file records null"),
        ("an extra source entry", lambda m: m["files"].update(extra=snap.unread_entry("hand-made")),
         "does not read"),
        ("no h-build entry", lambda m: m["files"].pop("h-build"), "has no entry for it")):
    forged_dir = os.path.join(TMP, f"forged-{len(FAILS)}-{label[:5].replace(' ', '')}", "2026-12-07")
    path = rewrite_manifest(s1, forged_dir, change)
    forged_repo = new_repo(os.path.basename(os.path.dirname(forged_dir)) + "-repo")
    publish(forged_repo, forged_dir, "2026-12-07", write(os.path.join(TMP, "STATUS.forged.md"), status_text(path)))
    rc, lines = verify(world, forged_repo)
    check(rc == 1 and any(line.startswith("FAIL") and needle in line for line in lines),
          f"A1 verify FAILs a manifest saying complete with {label}")
    rc, _, err = status("new", os.path.join(TMP, "STATUS.never.md"), forged_dir)
    check(rc == 2 and needle in err and not os.path.exists(os.path.join(TMP, "STATUS.never.md")),
          f"A1 status refuses it too, for that reason ({label})")

# A12: status and verify turn malformed input into refusals and FAIL lines, not tracebacks
bad_dir = os.path.join(TMP, "bad-json")
shutil.copytree(s1, bad_dir)
write(os.path.join(bad_dir, "manifest.json"), "{not json")
rc, _, err = status("new", os.path.join(TMP, "STATUS.bad.md"), bad_dir)
check(rc == 2 and "Traceback" not in err, "A12 status refuses a manifest that is not JSON (exit 2, no traceback)")
bad_repo = new_repo("bad-json-repo")
publish(bad_repo, bad_dir, "2026-12-07", write(os.path.join(TMP, "STATUS.badjson.md"),
                                               snap.STATUS_HEADER + f"snapshot: 2026-12-07 manifest="
                                               f"{snap.sha256(b'{not json')} prev=none rows=0\nchain: 1 snapshots, "
                                               "verified 2026-12-08T00:00:00Z\n"))
rc, lines = verify(world, bad_repo)
check(rc == 1 and any("is not a snapshot manifest" in line for line in lines),
      "A12 verify FAILs a manifest that is not JSON (exit 1, no traceback)")
corrupt_dir = os.path.join(TMP, "corrupt-gz", "2026-12-07")
shutil.copytree(s1, corrupt_dir)
with open(os.path.join(corrupt_dir, m1["files"]["red-main"]["path"]), "r+b") as fh:
    fh.seek(12)
    fh.write(b"\xff\xff\xff\xff")
corrupt_repo = new_repo("corrupt-gz-repo")
publish(corrupt_repo, corrupt_dir, "2026-12-07", os.path.join(TMP, "STATUS.1.md"))
rc, lines = verify(world, corrupt_repo)
check(rc == 1 and any(line.startswith("FAIL red-main") for line in lines),
      f"A12 verify FAILs a gz file that does not decompress or hash ({[x for x in lines if x.startswith('FAIL')][:2]})")
rc, _, err = status("new", os.path.join(TMP, "STATUS.corrupt.md"), corrupt_dir)
check(rc == 2 and "red-main" in err, "status refuses a snapshot whose file does not match its manifest")

# A11: a manifest rewritten in place with a newer snapshot.py is checked against the newer bytes
v2 = write(os.path.join(TMP, "snapshot-v2.py"), open(SCRIPT).read() + "\n# v2\n")
am_repo = new_repo("am-repo")
publish(am_repo, s1L, "2026-12-07", os.path.join(TMP, "STATUS.1L.md"))
am_dir = os.path.join(TMP, "am-snap")
path = rewrite_manifest(s1L, am_dir, lambda m: m["procedure"].update(sha256=snap.sha256(open(v2, "rb").read())))
publish(am_repo, am_dir, "2026-12-07", write(os.path.join(TMP, "STATUS.am.md"), status_text(path)), script=v2,
        message="rewrite in place")
rc, lines = verify(world, am_repo)
check(rc == 0 and any(line.startswith("PASS snapshot.py at") for line in lines),
      f"A11 snapshot.py is read at the commit that last modified the manifest (exit {rc})")
shallow = os.path.join(TMP, "shallow")
subprocess.run(["git", "clone", "-q", "--template=", "--depth", "1", "file://" + repo, shallow], check=True,
               capture_output=True)
rc, lines = verify(world, shallow)
check(rc == 2 and any("shallow" in line for line in lines), "A11 a shallow clone is UNREADABLE (exit 2)")
shallow_hooks = os.path.join(shallow, ".git", "hooks")
check(not (os.path.isdir(shallow_hooks) and os.listdir(shallow_hooks)),
      f"R18/A9 a clone made under the suite's default template, whose pre-commit hook refuses every commit, starts "
      f"with no hook ({sorted(os.listdir(shallow_hooks)) if os.path.isdir(shallow_hooks) else 'no hooks directory'})")

# R18/A3: verify reads the commit that last wrote a snapshot's manifest with git log --no-show-signature, and takes
# nothing from it but one commit sha. A box whose config sets log.showSignature makes git log print a signed commit's
# signature check before its sha. Each arm below puts a git first on PATH that is the real one except for its log:
# the first prints such a line unless --no-show-signature is given, and verify passes under it; the second prints a
# line before the sha whatever it is given, and verify calls that UNREADABLE, naming what git printed, rather than
# hand it on as a ref.
REAL_GIT = shutil.which("git")


def git_with_log_line(name, when):
    """A directory holding a `git` that runs the real one, its log printing `No signature` first when `when` holds."""
    wrap = os.path.join(TMP, name)
    os.makedirs(wrap)
    with open(os.path.join(wrap, "git"), "w") as fh:
        fh.write(f'#!/bin/sh\ncase " $* " in *" log "*) {when} && echo "No signature" ;; esac\n'
                 f'exec {shlex.quote(REAL_GIT)} "$@"\n')
    os.chmod(os.path.join(wrap, "git"), 0o755)
    return wrap


sig_repo = new_repo("signature-repo", rooted=False)
publish(sig_repo, s1L, "2026-12-07", os.path.join(TMP, "STATUS.1L.md"))
saved_path = os.environ["PATH"]
try:
    os.environ["PATH"] = git_with_log_line("git-shows-signatures",
                                           'case " $* " in *" --no-show-signature "*) false ;; esac') \
        + os.pathsep + saved_path
    shown = subprocess.run(["git", "-C", sig_repo, "log", "--format=%H", "-n", "1"], capture_output=True,
                           text=True).stdout
    rc_sig, lines_sig = verify(world, sig_repo)
    os.environ["PATH"] = git_with_log_line("git-prints-a-line", "true") + os.pathsep + saved_path
    rc_line, lines_line = verify(world, sig_repo)
finally:
    os.environ["PATH"] = saved_path
check(shown.startswith("No signature\n") and rc_sig == 0 and any(line.startswith("PASS snapshot.py at") for line in lines_sig),
      f"R18/A3 under a git whose log prints a signature line before the sha unless told --no-show-signature, verify "
      f"reads the publishing commit and passes (exit {rc_sig}; {[x for x in lines_sig if not x.startswith('PASS')][:2]})")
check(rc_line == 2 and any(line.startswith("UNREADABLE") and "'No signature" in line and "not one commit sha" in line
                           for line in lines_line),
      f"R18/A3 a git log that prints anything but one commit sha is UNREADABLE, naming what it printed, never a ref "
      f"(exit {rc_line}; {[x for x in lines_line if not x.startswith('PASS')][:2]})")


# R19/A2 and A10: verify reads snapshot.py only at a commit git log names. When git log names none, or fails, verify
# has not read the procedure, so the snapshot is UNREADABLE, and a failed read names git's own error rather than
# reading as a measured absence. Each arm puts first on PATH a git that is the real one except for its log.
def git_whose(name, word, body):
    """A directory holding a `git` that runs the real one, except that a git given the argument <word> (its log, or
    the shallow check's --is-shallow-repository) runs the shell <body> instead."""
    wrap = os.path.join(TMP, name)
    os.makedirs(wrap)
    with open(os.path.join(wrap, "git"), "w") as fh:
        fh.write(f'#!/bin/sh\ncase " $* " in *" {word} "*) {body} ;; esac\nexec {shlex.quote(REAL_GIT)} "$@"\n')
    os.chmod(os.path.join(wrap, "git"), 0o755)
    return wrap


@contextlib.contextmanager
def box_git_config(*pairs):
    """Every git started inside reads each (key, value) of <pairs> as config, as a box's own ~/.gitconfig would set
    it. Two homes, one for each kind of git: this suite's own gits (the controls) read them as environment keys after
    isolate_git's; snapshot.py's reads, which drop configuration given through the environment (R23/PA2) and read the
    user's config as git does, find them in the ~/.gitconfig of a HOME made for the block. On the way out isolate_git's
    keys alone, and HOME and XDG_CONFIG_HOME, are restored."""
    saved = {key: os.environ[key] for key in os.environ if key.startswith("GIT_CONFIG_")}
    saved_home = {key: os.environ.get(key) for key in ("HOME", "XDG_CONFIG_HOME")}
    first = int(os.environ["GIT_CONFIG_COUNT"])
    for i, (key, value) in enumerate(pairs, start=first):
        os.environ[f"GIT_CONFIG_KEY_{i}"], os.environ[f"GIT_CONFIG_VALUE_{i}"] = key, value
    os.environ["GIT_CONFIG_COUNT"] = str(first + len(pairs))
    home = tempfile.mkdtemp(prefix="box-home-", dir=TMP)
    with open(os.path.join(home, ".gitconfig"), "w", encoding="utf-8") as fh:
        for key, value in pairs:
            section, name = key.rsplit(".", 1)
            fh.write(f"[{section}]\n\t{name} = {value}\n")
    os.environ.update(HOME=home, XDG_CONFIG_HOME=os.path.join(home, ".config"))
    seen = [subprocess.run(["git", "config", "--get", key], capture_output=True, text=True, cwd=TMP,
                           env=snap.git_read_env()).stdout.strip() for key, _ in pairs]
    check(seen == [value for _, value in pairs],
          f"R24/A6 the box configuration {[key for key, _ in pairs]} is in force in the procedure's reads ({seen})")
    try:
        yield
    finally:
        for key in [key for key in os.environ if key.startswith("GIT_CONFIG_")]:
            del os.environ[key]
        os.environ.update(saved)
        for key, value in saved_home.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


@contextlib.contextmanager
def env_vars(**pairs):
    """Every git started inside sees each variable of <pairs> set, as a caller's environment would set it; on the way
    out each is restored to what it was, or unset."""
    saved = {key: os.environ.get(key) for key in pairs}
    os.environ.update(pairs)
    try:
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


try:
    os.environ["PATH"] = git_whose("git-log-says-nothing", "log", "exit 0") + os.pathsep + saved_path
    rc_none, lines_none = verify(world, sig_repo)
    os.environ["PATH"] = git_whose("git-log-fails", "log", 'echo "fatal: bad object 0123abcd" >&2; exit 128') \
        + os.pathsep + saved_path
    rc_fail, lines_fail = verify(world, sig_repo)
finally:
    os.environ["PATH"] = saved_path
check(rc_none == 2 and any(line.startswith("UNREADABLE no commit adding or modifying") for line in lines_none)
      and not any(line.startswith("PASS snapshot.py at") for line in lines_none),
      f"R19/A10 a git log that names no commit leaves the procedure unread: UNREADABLE, never a PASS without it (exit "
      f"{rc_none}; {[x for x in lines_none if not x.startswith('PASS')][:2]})")
check(rc_fail == 2 and any(line.startswith("UNREADABLE git log") and "exit 128" in line and "fatal: bad object" in line
                           for line in lines_fail)
      and not any("no commit adding or modifying" in line for line in lines_fail),
      f"R19/A2 a git log that fails is UNREADABLE naming git's exit and error, not the measured absence 'no commit' "
      f"(exit {rc_fail}; {[x for x in lines_fail if not x.startswith('PASS')][:2]})")
# A hook runs with GIT_DIR naming its own repository, which -C does not override: verify's own reads drop it, as
# pinned-read.sh does, and read the repository --root names.
os.environ["GIT_DIR"] = os.path.join(bad_repo, ".git")
try:
    rc_dir, lines_dir = verify(world, sig_repo)
finally:
    del os.environ["GIT_DIR"]
check(rc_dir == 0 and any(line.startswith("PASS snapshot.py at") for line in lines_dir),
      f"R19/A2 under an inherited GIT_DIR naming another repository, verify reads the one --root names and passes "
      f"(exit {rc_dir}; {[x for x in lines_dir if not x.startswith('PASS')][:2]})")
# log.showRoot=false hides a root commit's changes from git log, and the commit that adds a chain's first snapshot can
# be its repository's first: verify's log says --root.
sig_root = git(sig_repo, "rev-parse", "HEAD").strip()
with box_git_config(("log.showRoot", "false")):
    hidden = subprocess.run(["git", "-C", sig_repo, "log", "--format=%H", "--diff-filter=AM", "-n", "1", "HEAD", "--",
                             "ledgers/horizon/snapshots/2026-12-07/manifest.json"], capture_output=True, text=True)
    rc_root, lines_root = verify(world, sig_repo)
check(git(sig_repo, "rev-list", "--count", "HEAD").strip() == "1" and hidden.returncode == 0 and hidden.stdout == ""
      and rc_root == 0 and any(line.startswith(f"PASS snapshot.py at {sig_root[:12]}") for line in lines_root),
      f"R19 under log.showRoot=false, which hides the root commit from a plain git log (it named "
      f"{hidden.stdout.strip() or 'none'}), verify reads the snapshot published by a repository's first commit at "
      f"that commit (exit {rc_root}; {[x for x in lines_root if not x.startswith('PASS')][:2]})")

# R20/C1: verify reads the checkout only when git answers that it is complete. A git too old to know
# --is-shallow-repository echoes the flag back, and a git that fails, or prints nothing, has not answered: each is
# UNREADABLE, naming what git answered. Each arm puts first on PATH a git that is the real one except for that check.
shallow_answers = {}
for name, body in (("echoes-the-flag", "printf '%s\\n' --is-shallow-repository; exit 0"),
                   ("fails", 'echo "fatal: not a git repository" >&2; exit 128'),
                   ("says-nothing", "exit 0")):
    os.environ["PATH"] = git_whose(f"git-shallow-{name}", "--is-shallow-repository", body) + os.pathsep + saved_path
    try:
        shallow_answers[name] = verify(world, sig_repo)
    finally:
        os.environ["PATH"] = saved_path
named = {"echoes-the-flag": "answered '--is-shallow-repository', not false",
         "fails": "answered exit 128 ('fatal: not a git repository'), not false",
         "says-nothing": "answered nothing (exit 0), not false"}
unnamed = {name: (rc, [x for x in lines if not x.startswith("PASS")][:2]) for name, (rc, lines) in shallow_answers.items()
           if not (rc == 2 and any(line.startswith("UNREADABLE") and named[name] in line for line in lines)
                   and not any(line.startswith("PASS snapshot.py at") for line in lines))}
check(unnamed == {},
      f"R20/C1 a shallow check that echoes its flag back (an old git), that fails, or that prints nothing is "
      f"UNREADABLE, naming git's answer, and never a PASS ({len(shallow_answers)} arms; not so: {unnamed})")

# R20/A6 and R21/A1, A4: the recipe the procedure's docstring states. The weekly run resolves the ref once, right after
# its fetch, to a commit R, and reads everything at R (each file it saves, take's previous snapshot, status's chain): no
# later line names refs/remotes/origin/main, which any fetch of the shared checkout moves. Each of the recipe's two
# pushes gives every file it puts a --based-on: in the weekly push, STATUS.md, snapshot.py and both suites take the blob
# id of the very file the week read (git hash-object, raw), snapshot.py and the suites are put back from those files and
# STATUS.md from what status wrote from its read, and every snapshot file takes new; the first snapshot's push gives
# snapshot.py and the suites new and STATUS.md the bytes read. So a push onto a tip where any of the four moved after R
# is refused, rather than reverting a peer's fix or dropping another phase's line. The docstring joins each command's
# continued lines into one.
# P3b: the procedure and its suites live in qontinui-factory-evals (E) since plan Phase 3b, so the week reads STATUS.md
# alone off D and puts back no procedure: the manifest names E's commit instead.
RECIPE_FILES = ("ledgers/horizon/STATUS.md",)
PROCEDURE = "python3 -I E/weekly/snapshot.py"
doc_lines = [line.strip() for line in snap.__doc__.splitlines()]
recipe = []
# R24/A1: the recipe's first fetch stops the run when it fails, since a stale R would read and push on an old tip.
if "gitr git -C D fetch origin main || exit 4" in doc_lines:
    start = doc_lines.index("gitr git -C D fetch origin main || exit 4")
    end = next((i for i in range(start, len(doc_lines))
                if doc_lines[i].startswith("gitr git -C D fetch origin main &&")), len(doc_lines) - 1)
    recipe = doc_lines[start:end + 1]
off_recipe = []
if recipe[1:2] != ["R=$(gitr bash C/scripts/lib/pinned-read.sh --root D sha refs/remotes/origin/main)"]:
    off_recipe.append(f"the line after the fetch is not R's one resolve: {recipe[1:2]}")
reads = {}
for line in recipe:
    m = re.fullmatch(r"gitr bash C/scripts/lib/pinned-read\.sh --root D cat (\S+) (\S+)\s+--save (\S+)", line)
    if m:
        if m.group(1) != '"$R"':
            off_recipe.append(f"{m.group(2)} read at {m.group(1)}, not at R")
        reads[m.group(2)] = m.group(3)
if sorted(reads) != sorted(RECIPE_FILES):
    off_recipe.append(f"the week reads {sorted(reads)}")
off_recipe += [f"a line after R names the ref: {line[:90]}" for line in recipe[2:] if "refs/remotes/origin/main" in line]
takes = [line for line in recipe if line.startswith(f"{PROCEDURE} take")]
statuses = [line for line in recipe if line.startswith(f"{PROCEDURE} status")]
if len(takes) != 1 or not re.search(r'--prev-root D --prev-ref "\$R"(?!\S)', takes[0]):
    off_recipe.append(f"take does not read the previous snapshot at R: {takes}")
# P3b: take names the evaluator commit the week resolved, once, right after R, from E itself.
if recipe[2:3] != ['P=$(gitr git -C E rev-parse --verify "HEAD^{commit}")']:
    off_recipe.append(f"the line after R does not resolve P from E: {recipe[2:3]}")
if any(not re.search(r'--procedure-commit "\$P" --evals-root E(?!\S)', line) for line in takes):
    off_recipe.append(f"take does not name P and E: {takes}")
verifies = [line for line in recipe if f"{PROCEDURE} verify" in line]
if len(verifies) != 1 or not re.search(r"--evals-root E(?!\S)", verifies[0]):
    off_recipe.append(f"verify does not read the procedure from E: {verifies}")
suites = [line for line in recipe if line.endswith(("E/tests/snapshot_fixes.py E/weekly/snapshot.py",
                                                    "E/tests/snapshot_ledger.py E/weekly/snapshot.py "
                                                    "suite-fixture/2026-12-07"))]
if len(suites) != 2 or not takes or recipe.index(suites[-1]) > recipe.index(takes[0]):
    off_recipe.append(f"the two suites do not run on E's procedure before take: {suites}")
status_out = None
if len(statuses) == 1:
    m = re.search(r"--status-in (\S+) --status-out (\S+)", statuses[0])
    status_out = m and m.group(2)
    if not (m and m.group(1) == reads.get(RECIPE_FILES[0]) and re.search(r'--root D --ref "\$R"(?!\S)', statuses[0])):
        off_recipe.append(f"status does not run on the STATUS.md read, with its chain read at R: {statuses}")
else:
    off_recipe.append(f"the recipe runs status {len(statuses)} times")


def pushed(line):
    """({path: the file put}, {path: its --based-on}) of one push in the recipe."""
    puts = dict(re.findall(r"--put (\S+?)=(\S+)", line))
    based = dict(re.findall(r"--based-on (\S+?)=(\$\([^)]*\)|\S+)", line))
    return puts, based


def read_blob(path):
    """The --based-on that names the bytes the week read for <path>."""
    return f"$(gitr git -C D hash-object --no-filters --stdin < {reads.get(path)})"


pushes = [line for line in doc_lines if line.startswith("gitr bash C/scripts/plumbing-push.sh --root D")]
if len(pushes) != 2:
    off_recipe.append(f"the docstring states {len(pushes)} pushes, not the weekly run's and the first snapshot's")
else:
    for which, line in zip(("weekly", "first"), pushes):
        puts, based = pushed(line)
        if sorted(puts) != sorted(based) or not set(RECIPE_FILES) <= set(puts):
            off_recipe.append(f"the {which} push puts {sorted(puts)} and bases {sorted(based)}")
            continue
        for path in RECIPE_FILES:
            want = read_blob(path) if which == "weekly" or path == RECIPE_FILES[0] else "new"
            if based[path] != want:
                off_recipe.append(f"the {which} push bases {path} on {based[path]}, not {want}")
        for path in RECIPE_FILES[1:]:
            if puts[path] != reads.get(path):
                off_recipe.append(f"the {which} push puts {path} from {puts[path]}, not the file read")
        if puts[RECIPE_FILES[0]] != status_out:
            off_recipe.append(f"the {which} push puts STATUS.md from {puts[RECIPE_FILES[0]]}, not what status wrote")
        if any(path.endswith(".py") for path in puts):
            off_recipe.append(f"the {which} push puts a procedure or suite into D: {sorted(puts)}")
        others = {path: based[path] for path in puts if path not in RECIPE_FILES}
        if not others or any(value != "new" or not path.startswith("ledgers/horizon/snapshots/")
                             for path, value in others.items()):
            off_recipe.append(f"the {which} push's other files: {others}")
check(recipe and off_recipe == [],
      f"R21/A1/P3b the weekly run reads at one commit resolved once after its fetch, runs E's suites and E's procedure "
      f"at the commit P it resolves from E, and each push bases STATUS.md on the bytes read and every snapshot file on "
      f"new, putting no procedure or suite into D ({off_recipe})")

# R22/A1: the first snapshot's block runs take with --first and no previous snapshot, and status on the STATUS.md read
# at R with its chain read at R, the input its push's STATUS.md --based-on names; only an R that holds no STATUS.md
# takes new, which status refuses unless its read of R shows none (R22/A1 above).
first_off = []
all_takes = [line for line in doc_lines if line.startswith(f"{PROCEDURE} take --out snapshots/<date> ")]
all_statuses = [line for line in doc_lines if line.startswith(f"{PROCEDURE} status")
                and "--snapshot-dir snapshots/<date>" in line]
if len(all_takes) != 2 or len(all_statuses) != 2:
    first_off.append(f"the docstring states {len(all_takes)} takes and {len(all_statuses)} statuses, not two of each")
else:
    if not re.search(r"--first(?!\S)", all_takes[1]) or "--prev-" in all_takes[1]:
        first_off.append(f"the first block's take: {all_takes[1]}")
    # With no --prev-root, take needs the rules' checkout, and the week reads D only at R.
    if not re.search(r'--rules-root D --rules-ref "\$R"(?!\S)', all_takes[1]):
        first_off.append(f"the first block's take does not read the scan's rules in D at R: {all_takes[1]}")
    m = re.search(r"--status-in (\S+) --status-out (\S+)", all_statuses[1])
    if not (m and m.group(1) == reads.get(RECIPE_FILES[0]) and m.group(2) == status_out
            and re.search(r'--root D --ref "\$R"(?!\S)', all_statuses[1])):
        first_off.append(f"the first block's status does not run on the STATUS.md read, with its chain at R: "
                         f"{all_statuses[1]}")
    if len(pushes) == 2 and pushed(pushes[1])[1].get(RECIPE_FILES[0]) != read_blob(RECIPE_FILES[0]):
        first_off.append("the first block's push does not base STATUS.md on the copy status read")
    # R26/A1: the first snapshot starts the chain onto a STATUS.md holding no snapshot line, so it names that with
    # --replaces none, which status requires of it; the weekly snapshot chains, and gives neither flag.
    if not re.search(r"--replaces none(?!\S)", all_statuses[1]) or "--new-chain" in all_statuses[1]:
        first_off.append(f"the first block's status does not give --replaces none: {all_statuses[1]}")
    if "--replaces" in all_statuses[0] or "--new-chain" in all_statuses[0]:
        first_off.append(f"the weekly status gives --replaces or --new-chain: {all_statuses[0]}")
check(recipe and first_off == [],
      f"R22/A1 the first snapshot's block takes with --first, runs status on the STATUS.md read at R with its chain "
      f"at R and --replaces none (R26/A1), and bases its push's STATUS.md on that read ({first_off})")

# R22/A2: every git the recipe runs on D runs through gitr, which the recipe defines first, under the environment
# git_read_env() gives the procedure's own reads: the variables it drops dropped, replace refs off, a graft file that
# cannot exist. Then the recipe's own lines, under the definition the docstring states, against a checkout holding a
# replace ref for origin's tip: the read and its hash are of the tip's own STATUS.md, where without gitr they are of the
# commit the replace ref stands in for it.
gitr_off = []
gitr_defs = [line for line in doc_lines if line.startswith("gitr() {")]
gitr_def = gitr_defs[0] if len(gitr_defs) == 1 else ""
if not gitr_def:
    gitr_off.append(f"the docstring defines gitr {len(gitr_defs)} times")
elif doc_lines.index(gitr_def) + 1 != (doc_lines.index(recipe[0]) if recipe else -1):
    gitr_off.append("gitr is not defined on the line before the fetch")
env_part = gitr_def[gitr_def.find("env -u "):] if "env -u " in gitr_def else ""
dropped = set(re.findall(r"-u (GIT_[A-Z_]+)", env_part))
if dropped != set(snap.GIT_SCOPE_VARS) | set(snap.GIT_CONFIG_VARS) | {"GIT_SHALLOW_FILE"}:
    gitr_off.append(f"gitr drops {sorted(dropped)}, not git_read_env()'s {sorted(snap.GIT_SCOPE_VARS)}, "
                    f"{sorted(snap.GIT_CONFIG_VARS)} and GIT_SHALLOW_FILE")
gitr_sets = re.findall(r"(GIT_[A-Z_]+)=(\S+)", env_part)
if gitr_sets != [("GIT_NO_REPLACE_OBJECTS", "1"), ("GIT_GRAFT_FILE", "/dev/null/grafts")]:
    gitr_off.append(f"gitr sets {gitr_sets}")
if not env_part.endswith('"${drop[@]}" GIT_NO_REPLACE_OBJECTS=1 GIT_GRAFT_FILE=/dev/null/grafts "${keep[@]}" "$@"; }'):
    gitr_off.append(f"gitr's env does not drop the numbered keys, set its two variables and put the kept pairs back, "
                    f"in that order: {env_part[-140:]}")
if not gitr_def.endswith('"$@"; }'):
    gitr_off.append("gitr does not run its arguments")
# The docstring's command lines are those indented four spaces. On each, every git and every script run through bash
# must be gitr's argument, and none may change directory or name another git directory or work tree: a line spelled
# `git -C "D"`, `cd D && git`, or `git --git-dir=...` would otherwise escape the rule (R23/PA7).
command_lines = [line.strip() for line in snap.__doc__.splitlines() if line.startswith("    ")]
git_uses = [(line, m.start()) for line in command_lines if not line.startswith("gitr() {")
            for m in re.finditer(r"(?<![\w./-])(?:git|bash)(?![\w.-])", line)]
gitr_off += [f"not through gitr: {line[:100]}" for line, at in git_uses if line[max(0, at - 5):at] != "gitr "]
gitr_off += [f"changes directory or git dir: {line[:100]}" for line in command_lines
             if re.search(r"(?<![\w-])cd(?![\w-])|pushd|--git-dir|--work-tree", line)]
if len(git_uses) < 9:
    gitr_off.append(f"the recipe runs git on D and E {len(git_uses)} times, fewer than its 9 lines that do")
# R23/PA2: configuration given through the environment (an inherited url.<x>.insteadOf, as git -c's
# GIT_CONFIG_PARAMETERS, as GIT_CONFIG_COUNT with its keys, or as a GIT_CONFIG_GLOBAL naming another file) is not in
# force under gitr, nor in git_read_env(), and is in force without them.
# R24/A1: the credential.* pairs of GIT_CONFIG_COUNT are kept, renumbered (this fleet's GitHub credential helper comes
# that way, and the fetch and the push need it). R24/A5: a GIT_CONFIG_SYSTEM naming another file is dropped too (git
# reads it only without GIT_CONFIG_NOSYSTEM, which the injection unsets), and GIT_CONFIG_VARS is the literal list.
injected_conf = os.path.join(TMP, "injected.gitconfig")
with open(injected_conf, "w", encoding="utf-8") as fh:
    fh.write("[url \"file:///elsewhere/\"]\n\tinsteadOf = g:\n")
injected_sys = os.path.join(TMP, "injected-system.gitconfig")
with open(injected_sys, "w", encoding="utf-8") as fh:
    fh.write("[url \"file:///s/\"]\n\tinsteadOf = s:\n")
injected = {"GIT_CONFIG_PARAMETERS": "'url.file:///p/.insteadof'='p:'", "GIT_CONFIG_COUNT": "2",
            "GIT_CONFIG_KEY_0": "url.file:///k/.insteadOf", "GIT_CONFIG_VALUE_0": "k:",
            "GIT_CONFIG_KEY_1": "Credential.https://example.invalid.helper", "GIT_CONFIG_VALUE_1": "!true",
            "GIT_CONFIG_GLOBAL": injected_conf, "GIT_CONFIG_SYSTEM": injected_sys}
inj_env = {key: value for key, value in os.environ.items() if key != "GIT_CONFIG_NOSYSTEM"}
inj_env.update(injected)
URL_MARKERS = ("file:///p/", "file:///k/", "file:///elsewhere/", "file:///s/")
conf_seen, cred_seen = {}, {}
if gitr_def:
    for arm, prefix in (("gitr", "gitr "), ("plain", "")):
        script = (f"{gitr_def}\ncd {shlex.quote(TMP)}\n{prefix}git config --get-regexp '^url\\.'\n"
                  f"{prefix}git config --get-regexp '^credential\\.'\n")
        res = subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=inj_env)
        conf_seen[arm] = sorted(marker for marker in URL_MARKERS if marker in res.stdout)
        cred_seen[arm] = [line for line in res.stdout.splitlines() if "example.invalid" in line]
saved_env = {key: os.environ.get(key) for key in injected}
os.environ.update(injected)  # git_read_env() reads os.environ
try:
    read_env = snap.git_read_env()
finally:
    for key, value in saved_env.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
if conf_seen.get("gitr") != [] or conf_seen.get("plain") != sorted(URL_MARKERS):
    gitr_off.append(f"env-given url rewrites under gitr / without it: {conf_seen}")
# (gitr also drops the suite's GIT_CONFIG_GLOBAL, so the box's own ~/.gitconfig is read there: only the injected
# helper is compared)
if cred_seen.get("gitr") != ["credential.https://example.invalid.helper !true"] or cred_seen.get("plain") != cred_seen.get("gitr"):
    gitr_off.append(f"the env-given credential helper under gitr / without it: {cred_seen}")
read_conf = {key: value for key, value in read_env.items() if key.startswith("GIT_CONFIG")}
if read_conf != {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "Credential.https://example.invalid.helper",
                 "GIT_CONFIG_VALUE_0": "!true", **({"GIT_CONFIG_NOSYSTEM": os.environ["GIT_CONFIG_NOSYSTEM"]}
                                                     if "GIT_CONFIG_NOSYSTEM" in os.environ else {})}:
    gitr_off.append(f"git_read_env() keeps {read_conf}, not the credential pair alone, renumbered")
if snap.GIT_CONFIG_VARS != ("GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM",
                            "GIT_CONFIG"):
    gitr_off.append(f"GIT_CONFIG_VARS is {snap.GIT_CONFIG_VARS}")
replace_seen = {}
if gitr_def:
    origin = os.path.join(TMP, "replace-origin.git")
    work = new_repo("replace-work")
    subprocess.run(["git", "init", "-q", "--bare", "--template=", "--object-format=sha1", "-b", "main", origin], check=True)
    with open(os.path.join(work, "ledgers/horizon/STATUS.md"), "w", encoding="utf-8") as fh:
        fh.write("# Horizon programme status\nregistration: a\n")
    git(work, "add", "-A")
    git(work, "commit", "-q", "-m", "A")
    commit_a = git(work, "rev-parse", "HEAD")
    with open(os.path.join(work, "ledgers/horizon/STATUS.md"), "a", encoding="utf-8") as fh:
        fh.write("a5: a line the tip added\n")
    git(work, "commit", "-q", "-am", "B")
    commit_b = git(work, "rev-parse", "HEAD")
    blob_b = git(work, "rev-parse", f"{commit_b}:ledgers/horizon/STATUS.md")
    git(work, "push", "-q", origin, "main")
    dn = os.path.join(TMP, "replace-d")
    subprocess.run(["git", "clone", "-q", "--template=", origin, dn], check=True, capture_output=True)
    git(dn, "replace", commit_b, commit_a)
    for arm, prefix in (("gitr", "gitr "), ("plain", "")):
        script = (f"{gitr_def}\nD={shlex.quote(dn)}\nPR={shlex.quote(PINNED)}\ncd {shlex.quote(TMP)}\n"
                  f'{prefix}git -C "$D" fetch -q origin main\n'
                  f'R=$({prefix}bash "$PR" --root "$D" sha refs/remotes/origin/main)\n'
                  f'{prefix}bash "$PR" --root "$D" cat "$R" ledgers/horizon/STATUS.md --save S.{arm}.md >/dev/null 2>&1\n'
                  f'echo "$R $({prefix}git -C "$D" hash-object --no-filters --stdin < S.{arm}.md) '
                  f'$({prefix}git -C "$D" rev-parse "$R:ledgers/horizon/STATUS.md")"\n')
        res = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
        replace_seen[arm] = res.stdout.split()
    if replace_seen.get("gitr") != [commit_b, blob_b, blob_b]:
        gitr_off.append(f"under gitr the week reads {replace_seen.get('gitr')}, not B's {blob_b}")
    if not (len(replace_seen.get("plain", [])) == 3 and replace_seen["plain"][1] != blob_b
            and replace_seen["plain"][1] == replace_seen["plain"][2]):
        gitr_off.append(f"the fixture's replace ref is not in force without gitr: {replace_seen.get('plain')}")
check(recipe and gitr_off == [],
      f"R22/A2 every git the recipe runs on D ({len(git_uses)} uses) runs through gitr, defined first under "
      f"git_read_env()'s environment; configuration given through the environment is in force under neither (R23/PA2, "
      f"R24/A5) but for its credential pairs, which both keep (R24/A1); "
      f"with a replace ref for origin's tip, the week reads and hashes the tip's own STATUS.md under gitr, and the "
      f"replacement's without it; and no command line changes directory or git dir (R23/PA7) ({gitr_off})")

# R25/PA8: what gitr keeps of GIT_CONFIG_COUNT's pairs, branch by branch, is what kept_config_pairs() keeps and what
# each case expects: credential.* pairs alone, renumbered and matched in ASCII; a count of plain decimal digits, leading
# zeros dropped, five digits or more the cap; nothing for any other count, a pair whose value is unset, or variables a
# shell set without exporting them (git reads only the environment); trailing newlines dropped.
CRED = "credential.https://example.invalid.helper"
COUNT_CASES = [
    ("mixed", {"GIT_CONFIG_COUNT": "3", "GIT_CONFIG_KEY_0": "url.file:///k/.insteadOf", "GIT_CONFIG_VALUE_0": "k:",
               "GIT_CONFIG_KEY_1": "Credential.x.helper", "GIT_CONFIG_VALUE_1": "a",
               "GIT_CONFIG_KEY_2": CRED, "GIT_CONFIG_VALUE_2": "b"}, "", [("Credential.x.helper", "a"), (CRED, "b")]),
    ("substitution", {"GIT_CONFIG_COUNT": "a[$(touch count-case-ran)]", "GIT_CONFIG_KEY_0": CRED,
                      "GIT_CONFIG_VALUE_0": "x"}, "", []),
    ("twenty digits", {"GIT_CONFIG_COUNT": "9" * 20, "GIT_CONFIG_KEY_0": CRED, "GIT_CONFIG_VALUE_0": "x"}, "",
     [(CRED, "x")]),
    ("zero padded", {"GIT_CONFIG_COUNT": "00000", "GIT_CONFIG_KEY_0": CRED, "GIT_CONFIG_VALUE_0": "x"}, "", []),
    ("padded, gaps", {"GIT_CONFIG_COUNT": "0003", "GIT_CONFIG_KEY_2": CRED, "GIT_CONFIG_VALUE_2": "y"}, "", [(CRED, "y")]),
    ("value unset", {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": CRED}, "", []),
    ("leading blank", {"GIT_CONFIG_COUNT": " 1", "GIT_CONFIG_KEY_0": CRED, "GIT_CONFIG_VALUE_0": "x"}, "", []),
    ("not exported", {}, f"GIT_CONFIG_COUNT=1; GIT_CONFIG_KEY_0={CRED}; GIT_CONFIG_VALUE_0=x", []),
    ("count not exported", {"GIT_CONFIG_KEY_0": CRED, "GIT_CONFIG_VALUE_0": "x"}, "GIT_CONFIG_COUNT=1", []),
    ("arabic-indic digit", {"GIT_CONFIG_COUNT": "\u0661", "GIT_CONFIG_KEY_0": CRED, "GIT_CONFIG_VALUE_0": "x"}, "", []),
    ("key not exported", {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_VALUE_0": "x"}, f"GIT_CONFIG_KEY_0={CRED}", []),
    ("capital I with dot", {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "CREDENTİAL.x.helper", "GIT_CONFIG_VALUE_0": "x"},
     "", []),
    ("count with a trailing newline", {"GIT_CONFIG_COUNT": "1\n", "GIT_CONFIG_KEY_0": CRED, "GIT_CONFIG_VALUE_0": "x"}, "",
     []),
    ("padded count with a trailing newline", {"GIT_CONFIG_COUNT": "01\n", "GIT_CONFIG_KEY_0": CRED,
                                              "GIT_CONFIG_VALUE_0": "x"}, "", []),
    ("trailing newline", {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": CRED, "GIT_CONFIG_VALUE_0": "x\n"}, "",
     [(CRED, "x")]),
]
count_off = []
clean_env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_CONFIG_")}
# Each case runs under the C locale and under a UTF-8 one, where a bracket range such as 0-9 can match other scripts'
# digits. Where en_US.UTF-8 is not installed, bash falls back to C, and R26/A3 says so: that arm then tests nothing.
charmap = subprocess.run(["bash", "-c", "locale charmap"], capture_output=True, text=True,
                         env={**clean_env, "LC_ALL": "en_US.UTF-8"})
if charmap.stdout.strip() != "UTF-8" or charmap.stderr.strip():
    print(f"NOTE R26/A3 en_US.UTF-8 did not take effect here (charmap {charmap.stdout.strip()!r}): R25/PA8's UTF-8 arm "
          "ran under C, so a bracket range that matches other scripts' digits is not tested on this box")
for (name, case, preamble, want), locale_name in itertools.product(COUNT_CASES, ("C", "en_US.UTF-8")):
    name = f"{name} ({locale_name})"
    py_kept = snap.kept_config_pairs(case)
    case_dir = tempfile.mkdtemp(prefix="count-case-", dir=TMP)
    res = subprocess.run(["bash", "-c", f"{gitr_def}\ncd {shlex.quote(case_dir)}\n{preamble}\ngitr env -0"],
                         capture_output=True, env={**clean_env, **case, "LC_ALL": locale_name})
    said = dict(item.split(b"=", 1) for item in res.stdout.split(b"\0") if b"=" in item)
    n = int(said.get(b"GIT_CONFIG_COUNT", b"0"))
    sh_kept = [(said.get(f"GIT_CONFIG_KEY_{i}".encode(), b"").decode(), said.get(f"GIT_CONFIG_VALUE_{i}".encode(),
                                                                              b"").decode()) for i in range(n)]
    stray = sorted(key.decode() for key in said if key.startswith((b"GIT_CONFIG_KEY_", b"GIT_CONFIG_VALUE_"))
                   and int(key.decode().rsplit("_", 1)[1]) >= n)
    if res.returncode != 0 or py_kept != want or sh_kept != want or stray:
        count_off.append(f"{name}: gitr {sh_kept} (stray {stray}, exit {res.returncode}), kept_config_pairs() "
                         f"{py_kept}, want {want}")
    if os.path.exists(os.path.join(case_dir, "count-case-ran")):
        count_off.append(f"{name}: gitr ran a command the count named")
check(gitr_def != "" and count_off == [],
      f"R25/PA8 gitr and kept_config_pairs() keep the same pairs of GIT_CONFIG_COUNT in each of {len(COUNT_CASES)} "
      f"cases, under the C locale and a UTF-8 one, as each expects ({count_off})")

# R24/A7: the refusals the docstring names as a peer's snapshot (stop, and publish nothing) are status's own: the
# docstring quotes each of these three (R25/PA1 added the last; R26/A1 took out "this snapshot starts a chain", which a
# --replaces that does not match now answers first), and each, its "..." and <date> taken as gaps, occurs in cmd_status as written.
PEER_REFUSALS = ("manifest prev ... does not equal the last STATUS snapshot ...",
                 "STATUS already has a snapshot line for <date>",
                 "--replaces ... is not the last STATUS snapshot ...")
flat_doc = " ".join(snap.__doc__.split())
status_src = inspect.getsource(snap.cmd_status)
refusal_off = [f"the docstring does not quote {text!r}" for text in PEER_REFUSALS if f'"{text}"' not in flat_doc]
refusal_off += [f"cmd_status does not say {text!r}" for text in PEER_REFUSALS
                if not all(part.strip() in status_src for part in re.split(r"\.\.\.|<date>", text) if part.strip())]
check(refusal_off == [],
      f"R24/A7 the three status refusals the docstring quotes as a peer's snapshot occur in cmd_status as written "
      f"({refusal_off})")

# A10: a chain of two; then the first manifest changed under it, and a broken prev link
s2 = os.path.join(TMP, "s2", "2026-12-14")
rc, m2, err = take(world, s2, first=False, prev_dir=s1, date="2026-12-14")
s2L = os.path.join(TMP, "s2L", "2026-12-14")
s2L_manifest = legacy(s2, s2L, prev=snap.sha256(open(s1L_manifest, "rb").read()))
write(os.path.join(TMP, "STATUS.2L.md"), status_text(s1L_manifest, s2L_manifest))
check(rc == 0 and m2["prev"] == manifest_sha and (m2["files"]["tips"].get("detail_ids_by_source") or {}).get("previous_snapshot") == 6,
      f"e2e a second take chains onto the first and carries its 6 tip ids (exit {rc})")
# R10-A4: the manifest records the phase the take was run under, which --first does not decide
rc_np, m_np, _ = take(Universe(), os.path.join(TMP, "s-new-chain", "2026-12-07"), first=True, phase=4)
check(m1["phase"] == "Phase 1" and m2["phase"] == "Phase 4" and rc_np == 0 and m_np["phase"] == "Phase 4"
      and m_np["prev"] is None,
      f"R10-A4 the manifest's phase is the --phase the take ran under: the baseline Phase 1, a weekly take Phase 4, "
      f"and a weekly run's new chain (--first) Phase 4 ({m1['phase']}, {m2['phase']}, {m_np and m_np['phase']})")
rc, _, err = status(os.path.join(TMP, "STATUS.1.md"), os.path.join(TMP, "STATUS.2.md"), s2, root=repo)
check(rc == 0 and "chain: 2 snapshots, verified " in open(os.path.join(TMP, "STATUS.2.md")).read(),
      f"e2e status verifies the published chain, then chains the second snapshot ({err.strip()[:200]})")
publish(repo, s2, "2026-12-14", os.path.join(TMP, "STATUS.2.md"))
rc, lines = verify(world, repo, date="2026-12-14")
check(rc == 0 and any(line.startswith("PASS snapshot 2026-12-07: manifest.json hashes to") for line in lines),
      f"A10 verify re-hashes the earlier manifest of the chain (exit {rc})")
tampered = os.path.join(repo, "ledgers/horizon/snapshots/2026-12-07/manifest.json")
write(tampered, open(tampered).read().replace('"plan"', '"plan" ', 1))
git(repo, "commit", "-q", "-am", "tamper with the first manifest")
rc, lines = verify(world, repo, date="2026-12-14")
check(rc == 1 and any(line.startswith("FAIL snapshot 2026-12-07: manifest.json hashes to") for line in lines),
      "A10 an earlier manifest that no longer hashes to its STATUS line FAILs the later snapshot's verify")
git(repo, "revert", "--no-edit", "HEAD")
st_path = os.path.join(repo, "ledgers/horizon/STATUS.md")
text = open(st_path).read()
first_line = next(line for line in text.splitlines() if line.startswith("snapshot: 2026-12-07"))
write(st_path, text.replace(first_line, first_line.replace("prev=none", "prev=" + "e" * 64)))
git(repo, "commit", "-q", "-am", "break the first prev link")
rc, lines = verify(world, repo, date="2026-12-14")
check(rc == 1 and any(line.startswith("FAIL STATUS 2026-12-07 prev=") for line in lines),
      "A10 every prev link is checked, the first one included")
git(repo, "revert", "--no-edit", "HEAD")

# R19/A1: a box whose config sets log.follow=true makes a one-path git log follow copies, and to git each week's
# manifest is a copy of the week before. So the commit that last added or modified week 2's manifest must not be read
# as week 1's: verify's log says --no-follow. Two chains of two weeks: in the first, week 2's commit publishes the
# snapshot.py its manifest records; in the second, another, which the procedure check must FAIL.
follow = {}
for name, week2_script in (("follow-same", SCRIPT), ("follow-other", v2)):
    follow_repo = new_repo(name)
    publish(follow_repo, s1L, "2026-12-07", os.path.join(TMP, "STATUS.1L.md"))
    week1 = git(follow_repo, "rev-parse", "HEAD").strip()
    publish(follow_repo, s2L, "2026-12-14", os.path.join(TMP, "STATUS.2L.md"), script=week2_script)
    week2 = git(follow_repo, "rev-parse", "HEAD").strip()
    with box_git_config(("log.follow", "true")):
        followed = subprocess.run(["git", "-C", follow_repo, "log", "--format=%H", "--diff-filter=AM", "-n", "1",
                                   "HEAD", "--", "ledgers/horizon/snapshots/2026-12-14/manifest.json"],
                                  capture_output=True, text=True).stdout.strip()
        follow[name] = (week1, week2, followed, *verify(world, follow_repo, date="2026-12-14"))
w1, w2, followed, rc_same, lines_same = follow["follow-same"]
check(followed == w1 != w2 and rc_same == 0 and any(line.startswith(f"PASS snapshot.py at {w2[:12]}") for line in lines_same),
      f"R19/A1 under log.follow=true, where a plain git log of week 2's manifest names week 1's commit (it named "
      f"{followed[:12] or 'none'}; week 1 {w1[:12]}, week 2 {w2[:12]}), verify reads snapshot.py at week 2's commit "
      f"and passes (exit {rc_same}; {[x for x in lines_same if not x.startswith('PASS')][:2]})")
w1, w2, followed, rc_other, lines_other = follow["follow-other"]
check(followed == w1 != w2 and rc_other == 1 and any(line.startswith(f"FAIL snapshot.py at {w2[:12]}") for line in lines_other)
      and not any(line.startswith("PASS snapshot.py at") for line in lines_other),
      f"R19/A1 under log.follow=true, a week 2 whose commit publishes another snapshot.py than its manifest records "
      f"FAILs at week 2's commit, never PASSes at week 1's (exit {rc_other}; "
      f"{[x for x in lines_other if not x.startswith('PASS')][:2]})")

# R20/A2: every git read verify makes (pinned-read.sh's and its own) answers about the repository's commits as they
# are, not as another object or another history stands for them. A chain of two weeks whose week 2 publishes another
# snapshot.py than its manifest records. A replace ref standing the recorded snapshot.py's blob for week 2's (under
# refs/replace/, which a clone can fetch, or under the namespace GIT_REPLACE_REF_BASE names) must not make week 2 pass.
# A graft (the repository's info/grafts, or the file GIT_GRAFT_FILE names) or a shallow list (the file
# GIT_SHALLOW_FILE names) that leaves week 2's commit with no parent, so that a plain git log reads it as adding
# week 1's manifest, must not move week 1's read off week 1's commit. And GIT_SHALLOW_FILE naming no file must not make
# a shallow clone read as complete.
hist_repo = new_repo("history-repo")
publish(hist_repo, s1L, "2026-12-07", os.path.join(TMP, "STATUS.1L.md"))
h1 = git(hist_repo, "rev-parse", "HEAD")
publish(hist_repo, s2L, "2026-12-14", os.path.join(TMP, "STATUS.2L.md"), script=v2)
h2 = git(hist_repo, "rev-parse", "HEAD")
recorded_blob = git(hist_repo, "rev-parse", f"{h1}:ledgers/horizon/snapshot.py")
other_blob = git(hist_repo, "rev-parse", f"{h2}:ledgers/horizon/snapshot.py")


def week2_reads_recorded():
    """Whether a plain git read of week 2's snapshot.py gives the bytes its manifest records."""
    return subprocess.run(["git", "-C", hist_repo, "cat-file", "blob", f"{h2}:ledgers/horizon/snapshot.py"],
                          capture_output=True).stdout == open(SCRIPT, "rb").read()


def week1_logged_at_week2():
    """Whether a plain git log names week 2's commit as the last to add or modify week 1's manifest."""
    return subprocess.run(["git", "-C", hist_repo, "log", "--no-follow", "--root", "--format=%H", "--diff-filter=AM",
                           "-n", "1", "HEAD", "--", "ledgers/horizon/snapshots/2026-12-07/manifest.json"],
                          capture_output=True, text=True).stdout.strip() == h2


history = {"week 2, as published": (True, *verify(world, hist_repo, date="2026-12-14")),
           "week 1, as published": (True, *verify(world, hist_repo))}
git(hist_repo, "replace", other_blob, recorded_blob)
history["refs/replace/"] = (week2_reads_recorded(), *verify(world, hist_repo, date="2026-12-14"))
with box_git_config(("core.useReplaceRefs", "true")):
    history["refs/replace/, under a box's core.useReplaceRefs=true"] = (
        week2_reads_recorded(), *verify(world, hist_repo, date="2026-12-14"))
git(hist_repo, "replace", "-d", other_blob)
git(hist_repo, "update-ref", f"refs/alt/{other_blob}", recorded_blob)
with env_vars(GIT_REPLACE_REF_BASE="refs/alt/"):
    history["GIT_REPLACE_REF_BASE"] = (week2_reads_recorded(), *verify(world, hist_repo, date="2026-12-14"))
git(hist_repo, "update-ref", "-d", f"refs/alt/{other_blob}")
info_grafts = os.path.join(hist_repo, ".git", "info", "grafts")
os.makedirs(os.path.dirname(info_grafts), exist_ok=True)
write(info_grafts, h2 + "\n")
history["info/grafts"] = (week1_logged_at_week2(), *verify(world, hist_repo))
os.remove(info_grafts)
with env_vars(GIT_GRAFT_FILE=write(os.path.join(TMP, "graft-file"), h2 + "\n")):
    history["GIT_GRAFT_FILE"] = (week1_logged_at_week2(), *verify(world, hist_repo))
with env_vars(GIT_SHALLOW_FILE=write(os.path.join(TMP, "shallow-list"), h2 + "\n")):
    history["GIT_SHALLOW_FILE"] = (week1_logged_at_week2(), *verify(world, hist_repo))
with env_vars(GIT_SHALLOW_FILE=os.path.join(TMP, "no-shallow-list")):
    looks_complete = subprocess.run(["git", "-C", shallow, "rev-parse", "--is-shallow-repository"],
                                    capture_output=True, text=True).stdout.strip() == "false"
    history["GIT_SHALLOW_FILE naming no file"] = (looks_complete, *verify(world, shallow))
expected = {"week 2, as published": ("FAIL", h2), "refs/replace/": ("FAIL", h2),
            "refs/replace/, under a box's core.useReplaceRefs=true": ("FAIL", h2), "GIT_REPLACE_REF_BASE": ("FAIL", h2),
            "week 1, as published": ("PASS", h1), "info/grafts": ("PASS", h1), "GIT_GRAFT_FILE": ("PASS", h1),
            "GIT_SHALLOW_FILE": ("PASS", h1), "GIT_SHALLOW_FILE naming no file": ("UNREADABLE", None)}


def history_held(name):
    """Whether verify's answer under <name> is the one expected: snapshot.py read at the commit that published it."""
    bit, rc, lines = history[name]
    verdict, commit = expected[name]
    if verdict == "UNREADABLE":
        return bit and rc == 2 and any(line.startswith("UNREADABLE") and "answered 'true', not false" in line
                                       for line in lines)
    procedure = [line for line in lines if line.startswith(("PASS snapshot.py at", "FAIL snapshot.py at"))]
    return (bit and rc == (0 if verdict == "PASS" else 1) and len(procedure) == 1
            and procedure[0].startswith(f"{verdict} snapshot.py at {commit[:12]}"))


off = {name: (history[name][0], history[name][1], [x for x in history[name][2] if not x.startswith("PASS")][:2])
       for name in expected if not history_held(name)}
check(off == {},
      f"R20/A2 under a replace ref, a graft or a shallow list that changes what a plain read gives (each did), verify "
      f"reads snapshot.py at the commit that published the week, and a shallow clone stays UNREADABLE "
      f"({len(expected)} arms; not so, as (input bit, exit, lines): {off})")

# A8: a previous snapshot with no tips file; the chain walked back to the newest that has one
notips = os.path.join(TMP, "s2-notips")
path = rewrite_manifest(s2, notips, lambda m: m["files"].update(tips=snap.unread_entry("hand-made: no tips file")))
os.remove(os.path.join(notips, m2["files"]["tips"]["path"]))
s3 = os.path.join(TMP, "s3", "2026-12-21")
rc, m3, err = take(world, s3, first=False, prev_dir=notips, date="2026-12-21")
check(m3 is not None and m3["files"]["tips"]["state"] == "UNKNOWN"
      and any("carried along the chain may be incomplete" in r for r in m3["files"]["tips"]["reasons"]),
      "A8 a previous snapshot with no tips file (and no older one in reach) leaves tips UNKNOWN, not ok")
chain_repo = new_repo("chain-repo")
publish(chain_repo, s1, "2026-12-07", os.path.join(TMP, "STATUS.1.md"))
publish(chain_repo, notips, "2026-12-14", write(os.path.join(TMP, "STATUS.chain.md"),
                                                status_text(os.path.join(s1, "manifest.json"), path)))
with tempfile.TemporaryDirectory(dir=TMP) as dest:
    dirs, why = snap.fetch_prev(chain_repo, "HEAD", PINNED, dest)
    prev = snap.load_prev(dirs) if dirs else None
    check(len(dirs) == 2 and prev is not None and len(prev.ids) == 6 and prev.gap is not None
          and prev.gap["since"] == "2026-12-14" and "no tips file" in prev.gap["cause"]
          and prev.sha == snap.sha256(open(path, "rb").read()) and "2026-12-07" in prev.note,
          f"A8/B21 --prev-root walks back to the newest snapshot with a tips file, carries its ids, and names the "
          f"skipped one as a gap ({why or prev})")
s4 = os.path.join(TMP, "s4", "2026-12-21")
rc, m4, err = take(world, s4, first=False, prev_root=chain_repo, date="2026-12-21")
check(m4["files"]["tips"]["state"] == "UNKNOWN" and (m4["files"]["tips"].get("detail_ids_by_source") or {}).get("previous_snapshot") == 6
      and any("2026-12-14" in r for r in m4["files"]["tips"]["reasons"]),
      f"A8/B21 a take over that chain reads the walked-back ids, and tips is UNKNOWN for the skipped snapshot (exit {rc})")
other_tenant = os.path.join(TMP, "other-tenant")
rewrite_manifest(s1, other_tenant, lambda m: m["credential"].update(tenant_id=T2))
try:
    snap.load_prev([notips, other_tenant])
    check(False, "A8 a chain naming two tenants is refused")
except ValueError:
    check(True, "A8 a chain naming two tenants is refused")

# A7: too few tips makes take UNKNOWN, and status refuses it
s5 = os.path.join(TMP, "s5", "2026-12-07")
rc, m5, err = take(Universe(n_tips=3), s5)
check(rc == 3 and m5["state"] == "UNKNOWN" and any("verify gate" in r for r in m5["state_reasons"]),
      "A7 a snapshot with 3 tips is UNKNOWN at take (exit 3)")
rc, _, err = status("new", os.path.join(TMP, "STATUS.5.md"), s5)
check(rc == 2, "A7 status refuses it")

# A2 end to end: every card read failing makes the snapshot UNKNOWN
cardless = Universe()
cardless.cards_fail = True
rc, m6, err = take(cardless, os.path.join(TMP, "s6", "2026-12-07"))
check(rc == 3 and m6["files"]["citations"]["state"] == "UNKNOWN", "A2 a take with every card failing exits 3, citations UNKNOWN")

# A18 end to end: a unit deleted between the walk and its reads
gone = Universe()
gone.deleted_after_walk.add("u5")
rc, m7, err = take(gone, os.path.join(TMP, "s7", "2026-12-07"))
check(rc == 0 and m7["state"] == "complete" and m7["files"]["citations"].get("detail_units_deleted") == 1
      and m7["files"]["citations"]["unknown_rows"] == 0 and m7["files"]["verdicts"].get("detail_units_deleted") == 1
      and m7["files"]["verdicts"]["unknown_rows"] == 0,
      f"A18/B2/T3 one unit deleted after the walk: its citations and verdicts rows are deleted, and the snapshot stays "
      f"complete (exit {rc}; {m7 and m7['state_reasons'][:2]})")

# A14: a file that cannot be written is that source's UNKNOWN; the run goes on and writes its manifest
real_write = snap.write_source


def flaky_write(out_dir, src, rows):
    if src.name == "red-main":
        raise OSError("disk full")
    return real_write(out_dir, src, rows)


snap.write_source = flaky_write
try:
    s8 = os.path.join(TMP, "s8", "2026-12-07")
    rc, m8, err = take(world, s8)
finally:
    snap.write_source = real_write
check(m8 is not None and m8["files"]["red-main"]["state"] == "UNKNOWN"
      and "could not be written" in m8["files"]["red-main"]["reasons"][0] and rc == 0
      and m8["files"]["held-rows"]["state"] == "ok", f"A14 a write failure is that source's UNKNOWN; the run continues (exit {rc})")
blocked = os.path.join(TMP, "blocked")
os.makedirs(os.path.join(blocked, "red-main.jsonl.gz"))
src = snap.Source("red-main", "door")
src.rows = [{"id": 1}]
try:
    snap.write_source(blocked, src, src.rows)
    check(False, "A14 write_source raises when its file cannot be put in place")
except OSError:
    check(not os.path.exists(os.path.join(blocked, "red-main.jsonl.gz.part")),
          "A14 a write that fails leaves no partial file behind")

# A15: the intake re-read waits first, and the gap parameter is named for what it holds
flaky = Universe()
flaky.intake_flaky.add("o/r")
before = len(SLEEPS)
rc, m9, err = take(flaky, os.path.join(TMP, "s9", "2026-12-07"))
check(m9["files"]["intake"]["state"] == "ok" and m9["files"]["intake"].get("detail_rows_settled_on_reread") == 1
      and snap.REREAD_DELAY in SLEEPS[before:], "A15 an unsettled intake verdict is re-read after REREAD_DELAY")
check("cited_repos_gap" in inspect.signature(snap.read_intake).parameters, "A15 read_intake takes cited_repos_gap")

# ── round 3: B1, B4-B8, B11, B13-B17, B20, B22 ──────────────────────────────


def take_args(**over):
    args = dict(out=os.path.join(TMP, "unused", "2026-12-07"), first=True, prev_root=None, prev_dir=None,
                prev_ref="HEAD", pinned_read=PINNED, date="2026-12-07", workers=1, mcp_workers=1,
                min_credential_minutes=60, tenant=T1, limit_units=0, phase=1, procedure_commit=EVALS_COMMIT,
                evals_root=EVALS, rules_root=RULES_ROOT, rules_ref="HEAD")
    args.update(over)
    TODAY[0] = args["date"]
    return argparse.Namespace(**args)


write_token(fake_jwt(tenant_id=T1, device_id=D1))
raw_tips = snap.gunzip(open(os.path.join(s1, m1["files"]["tips"]["path"]), "rb").read())
check(raw_tips.isascii() and b"\\u2028" in raw_tips and b"\\u0085" in raw_tips and b"\\u2014" in raw_tips,
      "B1 row files are ASCII: U+2028, U+2029, U+0085 and other characters are escaped, not raw")
check(snap.text_lines("a b\u0085c\nd\n") == ["a b\u0085c", "d"] and snap.text_lines("") == []
      and snap.decode_rows("x.jsonl.gz", '{"a":"x y"}\n'.encode()) == [{"a": "x y"}],
      "B1 lines split on \\n alone, so a raw U+2028 inside a row (an older file) still parses as one row")
reg_in = write(os.path.join(TMP, "STATUS.reg.md"), snap.STATUS_HEADER + "registration: definitions x y commit=abc\n")
rc, _, err = status(reg_in, os.path.join(TMP, "STATUS.reg.out.md"), s1)
reg_out = open(os.path.join(TMP, "STATUS.reg.out.md"), encoding="utf-8", newline="").read() if rc == 0 else ""
check(rc == 0 and "registration: definitions x y commit=abc\n" in reg_out and reg_out.count("\nsnapshot: ") == 1,
      f"B1 status keeps another phase's line holding U+2028 whole ({err.strip()[:120]})")

rc, _, err = quiet(snap.cmd_take, take_args(out=os.path.join(TMP, "b4", "not-a-date")))
check(rc == 2 and "not named by --date" in err, "B4 take refuses an --out not named by --date (exit 2, before any read)")
wrong = os.path.join(TMP, "b4", "wrongname")
shutil.copytree(s1, wrong)
rc, _, err = status("new", os.path.join(TMP, "STATUS.b4.md"), wrong)
check(rc == 2 and "not named by the manifest's date" in err, "B4 status refuses a directory not named by the manifest's date")
path = rewrite_manifest(s1, os.path.join(TMP, "b4", "2026-12-15"), lambda m: m.update(date="2026-12-15"))
b4_repo = new_repo("b4-repo")
publish(b4_repo, os.path.dirname(path), "2026-12-07", write(os.path.join(TMP, "STATUS.b4v.md"), status_text(path).replace(
    "snapshot: 2026-12-15", "snapshot: 2026-12-07")))
rc, lines = verify(world, b4_repo)
check(rc == 1 and any(line.startswith("FAIL manifest date 2026-12-15") for line in lines),
      "B4 verify FAILs a manifest whose date is not the --date it is published under")

rc, _, err = quiet(snap.cmd_take, take_args(out=os.path.join(TMP, "b5", "2026-12-07"), tenant=None))
check(rc == 2 and "--first needs --tenant" in err, "B5 --first without --tenant is refused (exit 2)")
for bad_phase in (0, -1, None, "4", True, 2, 3, 5, 15, 41):
    rc, _, err = quiet(snap.cmd_take, take_args(out=os.path.join(TMP, "a4p", "2026-12-07"), phase=bad_phase))
    check(rc == 2 and "is not a plan phase that takes a snapshot: 1 (the baseline) or 4 (the weekly run)" in err
          and not os.path.exists(os.path.join(TMP, "a4p")),
          f"R10-A4/N11-2 take refuses --phase {bad_phase!r} before any read (exit {rc})")
other_phase = subprocess.run([sys.executable, "-I", SCRIPT, "take", "--out", os.path.join(TMP, "op", "2026-12-07"),
                              "--date", "2026-12-07", "--phase", "2", "--first", "--tenant", T1],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
check(other_phase.returncode == 2 and "invalid choice" in other_phase.stderr
      and not os.path.exists(os.path.join(TMP, "op")),
      f"N11-2 take's parser refuses --phase 2, a phase that takes no snapshot (exit {other_phase.returncode})")
no_phase = subprocess.run([sys.executable, "-I", SCRIPT, "take", "--out", os.path.join(TMP, "np", "2026-12-07"),
                           "--date", "2026-12-07", "--first", "--tenant", T1], stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True)
check(no_phase.returncode == 2 and "--phase" in no_phase.stderr and not os.path.exists(os.path.join(TMP, "np")),
      f"R10-A4 take without --phase is refused by its parser (exit {no_phase.returncode}), before any read")

headless = Universe()
headless.head_refs = {"evidence": {"adjacent": []}}
rc, m10, err = take(headless, os.path.join(TMP, "s10", "2026-12-07"))
check(m10["files"]["tips"]["state"] == "UNKNOWN"
      and any("evidence.findings list" in r for r in m10["files"]["tips"]["reasons"]),
      "B6 a head with no evidence.findings list makes tips UNKNOWN, not empty")
mixed = Universe()
lettered = "abcdefab-cdef-4abc-8def-abcdefabcdef"  # E2: upper() must change it
mixed.tips[lettered] = {**mixed.tips.pop(sorted(mixed.tips)[-1]), "finding_id": lettered}
mixed.head_refs = {"evidence": {"findings": [lettered.upper(), "not-a-uuid", *sorted(set(mixed.tips) - {lettered})],
                                "adjacent": []}}
rc, m11, err = take(mixed, os.path.join(TMP, "s11", "2026-12-07"))
t11 = m11["files"]["tips"]
tips11 = [json.loads(line) for line in snap.text_lines(snap.gunzip(open(os.path.join(
    TMP, "s11", "2026-12-07", t11["path"]), "rb").read()).decode())]
check(rc == 0 and t11["state"] == "partial" and t11.get("detail_ids_not_uuid") == {"head": 1} and t11["rows"] == 6
      and t11["unknown_rows"] == 0 and any(r["requested_id"] == lettered and r["state"] == "ok" for r in tips11),
      f"B20/E2 an uppercase uuid (with hex letters) is read lowercased; a non-uuid is counted and tips is partial "
      f"({t11['state']})")

blocker = os.path.join(TMP, "b7", "2026-12-07")
os.makedirs(os.path.dirname(blocker))
write(blocker, "a file, not a directory")
rc, _, err = quiet(snap.cmd_take, take_args(out=blocker))
check(rc == 2 and "cannot be used as a directory" in err and "Traceback" not in err,
      "B7 an --out that is a file is exit 2 with a reason, not a traceback")
rc, _, err = quiet(snap.cmd_take, take_args(out=os.path.join(TMP, "b7w", "2026-12-07"), workers=0))
check(rc == 2 and "--workers" in err, "B7 --workers 0 is refused (exit 2)")

good = fake_jwt(tenant_id=T1, device_id=D1)
write_token(good[:12] + "\n" + good[12:])
try:
    snap.Credential().token()
    check(False, "B8 a token holding a newline is refused")
except snap.CredentialError as exc:
    check("base64url" in str(exc), "B8 a token holding a newline is refused before it reaches a header")
write_token(good)


class LeakyConn(Conn):
    def request(self, method, url, body=None, headers=None):
        raise ValueError("Invalid header value b'Bearer SECRET-TOKEN-TEXT'")


RealCoord._conn = lambda self: LeakyConn()
try:
    leaky = RealCoord(snap.Credential(), base="http://127.0.0.1:1")
    status_l, why_l = leaky.get("/x", door="intake")
finally:
    RealCoord._conn = lambda self: Conn()
check(status_l is None and "ValueError" in str(why_l) and "SECRET" not in str(why_l) and not leaky.breaker_report(),
      "B8 a request http.client refuses reports only the exception type, and does not count against the door")


class UnitByIdCoord:
    def get(self, path, params=None, door=None, final=None):
        return 200, {"work_unit": {"id": "x", "slug": "s", "authored_at": "2026-12-01T00:00:00.000Z",
                                   "created_at": "2026-12-01T01:00:00+01:00", "updated_at": "2026-12-03T00:00:00Z"}}


then_unit = {"id": "x", "slug": "s", "authored_at": "2026-12-01T00:00:00Z", "created_at": "2026-12-01T00:00:00Z",
             "updated_at": "2026-12-02T00:00:00Z"}
check(snap.compare_unit(UnitByIdCoord(), "s", then_unit)[0] == "PASS"
      and snap.compare_unit(UnitByIdCoord(), "s", {**then_unit, "created_at": "2026-12-01T00:00:01Z"})[0] == "FAIL",
      "B11 compare_unit compares timestamps as instants, and a created_at at another instant FAILs")
verdict_b, line_b = snap.compare_unit(UnitByIdCoord(), "s", {**then_unit, "authored_at": "2026-12-01T00:00:01Z"})
check(verdict_b == "PASS" and "moved from 2026-12-01T00:00:01Z" in line_b,
      "PA-6 an authored_at at another instant is stated on a PASS line: coord's upsert may rewrite it")
tip_coord = FindingsCoord(lambda f: (200, {"findings": [{"finding_id": f, "created_at": "2026-11-20T00:00:00.000000Z",
                                                          "body": "b"}]}))
check(snap.compare_tip(tip_coord, fid, {"finding": {"finding_id": fid, "created_at": "2026-11-20T00:00:00Z"},
                                        "body_sha256": snap.body_digest({"body": "b"})})[0] == "PASS",
      "B11 compare_tip compares created_at as an instant")

check(m1["files"]["reverts"]["rows"] is None and m1["files"]["reverts"]["unknown_rows"] is None,
      "B13 the reverts entry, which has no file, has null counts")
check(m1["sources_readable"]["core_whole"] == list(snap.CORE_ENTRIES)
      and "citations" not in m6["sources_readable"]["core_whole"]
      and m6["sources_readable"]["core_whole"] == [n for n in snap.CORE_ENTRIES
                                                   if snap.core_short(n, m6["files"][n]) is None],
      "B14 core_whole is the test snapshot_state applies")

for bad in ("http://coord.example", "https://coord.example/api", "https://coord.example:99999",
            "https://u:p@coord.example", "https://"):
    check(snap.coord_base_problem(bad) is not None, f"B15 {bad} is refused as a coord base")
check(snap.coord_base_problem("https://coord.qontinui.io") is None and snap.coord_base_problem("https://h:8443/") is None,
      "B15 https://host[:port] is accepted")
saved_coord = snap.COORD
snap.COORD = "http://127.0.0.1:1"
try:
    rc, _, err = quiet(snap.cmd_take, take_args(out=os.path.join(TMP, "b15", "2026-12-07")))
finally:
    snap.COORD = saved_coord
check(rc == 2 and "https" in err and not os.path.exists(os.path.join(TMP, "b15")),
      "B15 take refuses a cleartext COORD_HTTP_URL before any read")
snap.COORD = "https://other.example"
try:
    rc, lines = verify(world, repo)
finally:
    snap.COORD = saved_coord
check(rc == 2 and any(line.startswith("UNREADABLE the snapshot was read from coord") for line in lines),
      "B15 verify re-reads a snapshot only from the coord it was read from")

SCRIPTED.update(statuses=[], default=503, tokens=[], body=None, retry_after=None)
coord = RealCoord(snap.Credential(), base="http://127.0.0.1:1")
for _ in range(snap.BREAKER_THRESHOLD):
    coord.get("/x", door="intake")
until, opened = coord.breakers["intake"]["open_until"], coord.breakers["intake"]["opened"]
coord._settle("intake", True, "a stale failure", False)
coord._settle("intake", False, "a stale success", False)
check(coord.breakers["intake"]["open_until"] == until and coord.breakers["intake"]["opened"] == opened
      and coord.breaker_open("intake"), "B16 a request admitted before the breaker opened settles nothing while it is open")
CLOCK[0] += snap.BREAKER_COOL_DOWN + 1
why_p, probe = coord._admit("intake")
coord._settle("intake", False, "", probe)
check(why_p is None and probe and not coord.breaker_open("intake"), "B16 only the probe's answer closes it")

big = {"jsonrpc": "2.0", "id": 1, "result": {"structuredContent": {"big": "x" * 6000}}}
SCRIPTED.update(statuses=[], default=200, body=("event: message\r\ndata: " + json.dumps(big) + "\r\n\r\n").encode())
try:
    result, err_t = RealCoord(snap.Credential(), base="http://127.0.0.1:1").tool("coord_pr_status", {"repo": "o/r", "number": 1})
finally:
    SCRIPTED["body"] = None
check(err_t is None and result == {"big": "x" * 6000}, "B17 an SSE-framed answer longer than 4000 characters is parsed whole")

tok_env = fake_jwt(tenant_id=T1, device_id=D1, jti="env")
tok_file = fake_jwt(tenant_id=T1, device_id=D1, jti="file")
write_token(tok_file)
os.environ["COORD_DEVICE_JWT"] = tok_env
try:
    SCRIPTED.update(statuses=[401], default=200, tokens=[])
    status_e, _ = RealCoord(snap.Credential(), base="http://127.0.0.1:1").get("/y", door="verdicts")
    check(status_e == 200 and SCRIPTED["tokens"] == [tok_env, tok_file],
          "B22 a 401 on $COORD_DEVICE_JWT is resent with the file's token")
    write_token(fake_jwt(tenant_id=T1, device_id=D1, exp=int(time.time()) + 30))
    SCRIPTED.update(statuses=[401], default=200, tokens=[])
    status_e, _ = RealCoord(snap.Credential(), base="http://127.0.0.1:1").get("/y", door="verdicts")
    check(status_e == 200 and SCRIPTED["tokens"] == [tok_env, tok_env],
          "B22 with no usable file token the refused one is sent once more")
finally:
    os.environ.pop("COORD_DEVICE_JWT")
    write_token(fake_jwt(tenant_id=T1, device_id=D1))
SCRIPTED.update(statuses=[503], default=200, tokens=[], retry_after="²")
try:
    status_r, _ = RealCoord(snap.Credential(), base="http://127.0.0.1:1").get("/y", door="verdicts")
    check(status_r == 200, "B22 a Retry-After of non-ASCII digits is ignored, not raised")
except ValueError as exc:
    check(False, f"B22 a Retry-After of non-ASCII digits raised {exc!r}")
finally:
    SCRIPTED["retry_after"] = None

# ── round 4: A1-A13, D1-D3, E1-E5 (R4) ─────────────────────────────────────

# R4/A1: citations and verdicts must cover the walked units, one row each, under the walked id
pop = pop_rows()
check(snap.population_problems(pop) == [], "R4/A1 control: one row per walked unit under its id is no problem")
short_pop = {**pop, "citations": pop["citations"][:4]}
check(any("citations has no row for 2 of the 6 walked units" in p for p in snap.population_problems(short_pop)),
      "R4/A1 citations covering 4 of 6 walked units is named")
stray_pop = {**pop, "verdicts": [*pop["verdicts"], {"slug": "zz", "work_unit_id": "x", "state": "ok"}]}
check(any("verdicts holds 1 rows naming no slug the walk served" in p for p in snap.population_problems(stray_pop)),
      "R4/A1 a verdicts row for a slug the walk did not serve is named")
twice_pop = {**pop, "citations": [*pop["citations"], dict(pop["citations"][0])]}
check(any("slugs with more than one row" in p for p in snap.population_problems(twice_pop)),
      "R4/A1 a slug with two citations rows is named")
other_pop = {**pop, "verdicts": [dict(r, work_unit_id="other") if r["slug"] == "u2" else r for r in pop["verdicts"]]}
check(any("another work unit id" in p for p in snap.population_problems(other_pop)),
      "R4/A1/A8 a verdicts row under another work unit id than the walk served is named")
state, reasons = state_with(files_with(), rows=short_pop)
check(state == "UNKNOWN" and any("do not cover the walked work units" in r for r in reasons),
      "R4/A1 snapshot_state makes a snapshot whose citations miss walked units UNKNOWN")
state, reasons = state_with(files_with(), limit_units=2)
check(state == "SMOKE" and any("--limit-units 2" in r for r in reasons), "R4/A1 limit_units 2 is SMOKE")
state, reasons = state_with(files_with(), limit_units=None)
check(state == "UNKNOWN" and any("limit_units is None" in r for r in reasons),
      "R4/A1 a manifest that records no limit_units is UNKNOWN")
s12 = os.path.join(TMP, "s12", "2026-12-07")
rc, m12, err = take(world, s12, limit_units=2)
check(rc == 3 and m12["state"] == "SMOKE" and m12["limit_units"] == 2 and m12["files"]["citations"]["rows"] == 2
      and m12["files"]["verdicts"]["rows"] == 2, f"R4/A1 a --limit-units take records limit_units and reads SMOKE ({rc})")
relabelled = os.path.join(TMP, "s12-relabelled", "2026-12-07")
path = rewrite_manifest(s12, relabelled, lambda m: m.update(state="complete", limit_units=0))
rc, _, err = status("new", os.path.join(TMP, "STATUS.12.md"), relabelled)
check(rc == 2 and "do not cover the walked work units" in err and not os.path.exists(os.path.join(TMP, "STATUS.12.md")),
      "R4/A1 status refuses a smoke run relabelled complete, for the units it did not read")
pop_repo = new_repo("pop-repo")
publish(pop_repo, relabelled, "2026-12-07", write(os.path.join(TMP, "STATUS.pop.md"), status_text(path)))
rc, lines = verify(world, pop_repo)
check(rc == 1 and any(line.startswith("FAIL manifest state complete") and "do not cover" in line for line in lines),
      f"R4/A1 verify FAILs it too (exit {rc})")

# R4/A2: a stamp coord serves with confidence withheld is its own state, counted apart, and partial
uncorroborated = {"pr_state": "merged", "merged_at": "2026-12-01T00:00:00Z", "land_stamp": "terminal_uncorroborated"}
src = cite(UnitCoord(card_of=lambda pair: uncorroborated if pair[1] in (0, 1) else None))
card0 = next(c for r in src.rows for c in r.get("citations", []) if c["pr_number"] == 0)["coord_pr"]
state, _ = state_with(files_with(citations=entry_of(src)))
check(src.state == "partial" and src.extra["pr_cards_land_uncorroborated"] == 2 and src.extra["pr_cards_land_unknown"] == 0
      and card0["merged_at_state"] == "uncorroborated" and "withholds confidence" in card0["merged_at_state_reason"]
      and state == "complete" and any("terminal_uncorroborated" in r for r in src.reasons)
      and snap.recount("citations", entry_of(src), src.rows) == [],
      "R4/A2 two of three stamps uncorroborated: counted apart, citations partial, the snapshot complete, recount agrees")
no_uncorroborated_count = dict(files_with()["citations"])
del no_uncorroborated_count["detail_pr_cards_land_uncorroborated"]
check(snap.card_rule(no_uncorroborated_count) == "the entry records no PR-card counts",
      "R4/A2 a citations entry that does not count its uncorroborated stamps is not whole")

# R4/A3: an answer carrying merged_degraded_reason is kept, counted, and makes citations partial
src = cite(UnitCoord(degraded={"u1"}))
row1 = next(r for r in src.rows if r["slug"] == "u1")
check(src.state == "partial" and src.extra["units_merged_degraded"] == 1 and row1["state"] == "ok"
      and row1["merged_degraded_reason"]["note"] == "degraded" and any("merged_degraded_reason" in r for r in src.reasons)
      and snap.recount("citations", entry_of(src), src.rows) == [],
      "R4/A3 merged_degraded_reason is kept on its row, counted, and makes citations partial")
check(any("units_merged_degraded 1 in the file" in p
          for p in snap.recount("citations", {**entry_of(src), "detail_units_merged_degraded": 0}, src.rows)),
      "R4/A3 recount checks the degraded answers an entry counts")

# R4/A4: a page carrying vet_state_error is kept on its rows; work-units is partial, and the run goes on
vetless = Universe()
vetless.vet_state_error = {"error": "vet_state_read_failed",  # coord's shape (coord-wur.rs), a long pg chain
                           "message": "db error: relation coord.work_unit_vet_state does not exist; " + "caused by " * 60}
s13 = os.path.join(TMP, "s13", "2026-12-07")
rc, m13, err = take(vetless, s13)
wu13 = m13["files"]["work-units"]
rows13 = [json.loads(line) for line in snap.text_lines(snap.gunzip(open(os.path.join(s13, wu13["path"]), "rb").read()).decode())]
check(rc == 0 and m13["state"] == "complete" and wu13["state"] == "partial" and wu13.get("detail_vet_state_unknown_rows") == 6
      and all(r[snap.PAGE_VET_ERROR] == vetless.vet_state_error for r in rows13) and m13["files"]["citations"]["rows"] == 6,
      f"R4/A4 vet_state_error is kept on each row, work-units is partial, and the run reads on (exit {rc})")
check(any("vet_state_unknown_rows 6 in the file" in p
          for p in snap.recount("work-units", {**wu13, "detail_vet_state_unknown_rows": 0}, rows13)),
      "R4/A4 recount checks the rows an entry counts as vet_state UNKNOWN")

# R4/A5: the chain gap is sticky: a carrier whose own tips entry is UNKNOWN passes the gap on
prev3 = snap.load_prev([s3])
check(m3["files"]["tips"]["state"] == "UNKNOWN" and (m3["files"]["tips"].get("detail_chain_gap") or {}).get("since") == "2026-12-14"
      and prev3.gap == m3["files"]["tips"].get("detail_chain_gap"),
      f"R4/A5/R5-2 carrying from a snapshot whose tips entry is UNKNOWN passes on the first gap, unchanged ({prev3.gap})")
s14 = os.path.join(TMP, "s14", "2026-12-28")
rc, m14, err = take(world, s14, first=False, prev_dir=s3, date="2026-12-28")
check(m14 is not None and m14["files"]["tips"]["state"] == "UNKNOWN"
      and m14["files"]["tips"].get("detail_chain_gap") is not None
      and m14["files"]["tips"].get("detail_chain_gap") == m3["files"]["tips"].get("detail_chain_gap")
      and any("since the 2026-12-14 snapshot" in r and "permanent" in r for r in m14["files"]["tips"]["reasons"]),
      f"R4/A5/R5-2 one hop later tips is still UNKNOWN, naming where the chain first lost ids (exit {rc})")
own_gap = os.path.join(TMP, "own-gap", "2026-12-07")
rewrite_manifest(s1, own_gap, lambda m: m["files"]["tips"].update(state="UNKNOWN", reasons=["a window at the cap"],
                                                                  detail_union_gaps=["a window at the cap"]))
gap = snap.load_prev([own_gap]).gap
check(gap == {"since": "2026-12-07", "cause": "its union of tip ids was not known whole: a window at the cap"},
      f"R5-2 a carrier whose own union was not whole is where the gap begins, with that reason ({gap})")
check(snap.load_prev([os.path.join(TMP, "s11", "2026-12-07")]).gap is None,
      "R4/A5 a carrier whose tips entry is partial (its ids whole) passes no gap")

# R4/A6: red-main's count is a reading only when coord establishes the kind
for kinds, readable in (([], True), (["red_main"], False), (None, False)):
    probe = Universe()
    probe.unknown_kinds = kinds
    src = snap.read_red_main(probe.coord_class()(None))
    check((src.state == "ok") == readable and (readable or "unknown_kinds" in src.reasons[-1]),
          f"R4/A6 red-main with unknown_kinds {kinds!r} reads {'ok' if readable else 'UNKNOWN'} ({src.state})")


# R4/A7 and W1 to W20: a findings window is read whole or says why not, under the page cap coord echoes
class WindowCoord:
    """`pages` is a list of (row numbers, extra fields); page n is served for cursor "c<n>", page 0 for none. A page
    given as an int is that http status. `later` replaces page 0 from its second read on."""
    def __init__(self, pages, limit=2, later=None):
        self.pages, self.limit, self.later, self.asked = pages, limit, later, []
        self.filters = []

    def get(self, path, params=None, door=None, final=None):
        cursor = (params or {}).get("cursor")
        first = cursor is None and None not in self.asked
        self.asked.append(cursor)
        self.filters.append({k: v for k, v in (params or {}).items() if k != "cursor"})
        page = self.pages[int(cursor[1:]) if cursor else 0]
        if cursor is None and not first and self.later is not None:
            page = self.later
        if isinstance(page, int):
            return page, {"error": "down"}
        numbers, extra = page
        return 200, {"findings": [{"finding_id": str(uuid.UUID(int=i))} for i in numbers], "limit": self.limit, **extra}


def numbers_of(rows):
    return [uuid.UUID(r["finding_id"]).int for r in rows]


MORE = {"truncated": True}
LAST = {"truncated": False, "next_cursor": None}
_, meta_w = snap.window(WindowCoord([(range(50), {})], limit=50), {"topic": "t"})
check("filled coord's 50-row page" in str(meta_w["incomplete"]) and meta_w["page_cap"] == 50,
      "R4/A7 50 rows under an echoed limit of 50, with no cursor served, is not known whole")
_, meta_w = snap.window(WindowCoord([(range(50), {})], limit=100), {"topic": "t"})
check(meta_w["incomplete"] is None, "R4/A7 50 rows under an echoed limit of 100 is whole")
_, meta_w = snap.window(WindowCoord([(range(2), LAST)]), {"topic": "t"})
check(meta_w["incomplete"] is None and meta_w["pages"] == 1, "W1 a full page that says truncated false is whole")

three = [([1, 2], {**MORE, "next_cursor": "c1"}), ([3, 4], {**MORE, "next_cursor": "c2"}), ([5], LAST)]
coord_w = WindowCoord(three)
rows_w, meta_w = snap.window(coord_w, {"topic": "t"})
check(numbers_of(rows_w) == [1, 2, 3, 4, 5] and meta_w["incomplete"] is None and meta_w["pages"] == 3
      and meta_w["rows"] == 5 and coord_w.asked == [None, "c1", "c2", None]
      and coord_w.filters == [{"topic": "t", "limit": "100"}] * 4,
      "W2 a truncated window is walked by next_cursor to its last page, and page 1 is read again")
rows_w, meta_w = snap.window(WindowCoord(three, later=([9, 1], {**MORE, "next_cursor": "c1"})), {"topic": "t"})
check(numbers_of(rows_w) == [1, 2, 3, 4, 5, 9] and meta_w["incomplete"] is None and meta_w["rows_added_on_reread"] == 1,
      "W3 a row that landed ahead of the cursor mid-walk is added once")
rows_w, meta_w = snap.window(WindowCoord([three[0], 503, three[2]]), {"topic": "t"})
check(numbers_of(rows_w) == [1, 2] and "page 2 could not be read" in str(meta_w["incomplete"]),
      "W4 a walk whose page fails keeps its rows and is not whole")
rows_w, meta_w = snap.window(WindowCoord(three, later=503), {"topic": "t"})
check(len(rows_w) == 5 and "page 1 could not be read again" in str(meta_w["incomplete"]),
      "W5 a walk whose page 1 cannot be read again is not known whole")
rows_w, meta_w = snap.window(WindowCoord(three, later=([8, 9], {**MORE, "next_cursor": "c1"})), {"topic": "t"})
check("every row of page 1 was new" in str(meta_w["incomplete"]),
      "W6 a re-read page 1 holding only new rows may hide more, so the walk is not known whole")
_, meta_w = snap.window(WindowCoord([three[0], ([3], {**MORE, "next_cursor": "c1"})]), {"topic": "t"})
check("already followed" in str(meta_w["incomplete"]), "W7 a cursor served twice stops the walk, which is not whole")
_, meta_w = snap.window(WindowCoord([([1], MORE)]), {"topic": "t"})
check("no next_cursor" in str(meta_w["incomplete"]), "W8 truncated true with no cursor is not whole")
_, meta_w = snap.window(WindowCoord([([1], {"next_cursor": "c1"}), ([2], LAST)]), {"topic": "t"})
check(meta_w["pages"] == 2, "W12 a short page that does not say truncated but serves a cursor is walked on")
rows_w, meta_w = snap.window(WindowCoord([three[0], ([], {"available": False})]), {"topic": "t"})
check(numbers_of(rows_w) == [1, 2] and "available: false" in str(meta_w["incomplete"]),
      "W13 available: false on a later page is not an empty last page")
endless = [([i], {**MORE, "next_cursor": f"c{i + 1}"}) for i in range(snap.WINDOW_MAX_PAGES + 1)]
_, meta_w = snap.window(WindowCoord(endless), {"topic": "t"})
check("still truncated after" in str(meta_w["incomplete"]) and meta_w["pages"] == snap.WINDOW_MAX_PAGES,
      "W14 a walk past the page limit stops and is not whole")
coord_w = WindowCoord(three)
rows_w, meta_w = snap.window(coord_w, {"topic": "t"}, newest_page_only=True)
check(numbers_of(rows_w) == [1, 2] and coord_w.asked == [None] and meta_w["incomplete"] is not None,
      "W9 newest_page_only reads page 1 alone and says so")
rows_w, meta_w = snap.window(WindowCoord(three, later=([9], {**MORE, "next_cursor": "c1"})), {"topic": "t"})
check("held no row already read" in str(meta_w["incomplete"]) and numbers_of(rows_w) == [1, 2, 3, 4, 5, 9],
      "W15 a short re-read page 1 that is truncated and holds only new rows is not known whole")
_, meta_w = snap.window(WindowCoord(three, later=([9], LAST)), {"topic": "t"})
check(meta_w["incomplete"] is None, "W16 a re-read page 1 that says it is the last page is whole")


class OddRowCoord(WindowCoord):
    """WindowCoord whose every page also serves a row that is not an object."""
    def get(self, path, params=None, door=None, final=None):
        status, doc = super().get(path, params, door, final)
        return status, {**doc, "findings": doc["findings"] + ["not a row"]}


rows_w, meta_w = snap.window(OddRowCoord([([1], LAST)], limit=100), {"topic": "t"})
check(numbers_of(rows_w) == [1] and "not an object" in str(meta_w["incomplete"]) and meta_w["rows_not_objects"] == 1,
      "W17 a dropped row that is not an object leaves the window not whole")
held_w = snap.read_held_rows(OddRowCoord([([], LAST)], limit=100), 1)
check(held_w.state == "UNKNOWN" and any("not an object" in r for r in held_w.reasons),
      f"W18 held-rows is UNKNOWN when its journal window drops a row ({held_w.state})")
for value in (None, "false"):
    _, meta_w = snap.window(WindowCoord([([1], {"truncated": value})], limit=100), {"topic": "t"})
    check(f"answered truncated {value}" in str(meta_w["incomplete"]),
          f"W19 a short page that says truncated {value!r} with no cursor is not whole")
_, meta_w = snap.window(WindowCoord([([1], {**MORE, "next_cursor": ""})]), {"topic": "t"})
check("not a cursor" in str(meta_w["incomplete"]) and meta_w["pages"] == 1,
      "W20 an unusable next_cursor stops the walk, which is not whole")
rows_w, meta_w = snap.window(WindowCoord([503]), {"topic": "t"})
check(rows_w is None and "http 503" in str(meta_w.get("error")), "W10 a page 1 that cannot be read is no window")


# R4/A8 and E4/B2b: a per-unit answer for another unit id is UNKNOWN; a 404 the unit's own read does
# not confirm stays UNKNOWN
src = cite(UnitCoord(other_id={"u2"}))
row2 = next(r for r in src.rows if r["slug"] == "u2")
check(row2["state"] == "UNKNOWN" and row2["answered_work_unit_id"] == "re-created" and row2["work_unit_id"] == units(3)[2]["id"]
      and src.state == "partial", "R4/A8 a citations answer naming another work unit id is an UNKNOWN row")


class VerdictCoord:
    def __init__(self, missing=(), alive=(), other_id=(), misrouted=()):
        self.missing, self.alive, self.other_id, self.misrouted = set(missing), set(alive), set(other_id), set(misrouted)

    def get(self, path, params=None, door=None, final=None):
        if path == "/coord/verification/verdicts":
            slug = params["work_unit_slug"]
            if slug in self.missing:
                return 404, {"error": "work_unit_not_found"}
            wid = "re-created" if slug in self.other_id else str(uuid.UUID(int=100 + int(slug[1:])))
            return 200, {"degraded": False, "work_unit_id": wid, "standing": None, "verdicts": []}
        slug = urllib.parse.unquote(path.split("/")[3])
        if slug in self.alive:
            return 200, {"work_unit": {"slug": slug}}
        return (404, "") if slug in self.misrouted else (404, dict(COORD_404))

    def reset_breaker(self, door):
        pass

    def breaker_open(self, door):
        return False


vsrc = snap.read_verdicts(VerdictCoord(missing={"u1"}, alive={"u1"}, other_id={"u2"}), units(3), 2)
by_slug = {r["slug"]: r for r in vsrc.rows}
check(by_slug["u1"]["state"] == "UNKNOWN" and by_slug["u1"].get("http_status") == 404 and vsrc.extra["units_deleted"] == 0,
      "R4/E4/B2b a verdicts 404 the unit's own read answers 200 to stays UNKNOWN, not deleted")
check(by_slug["u2"]["state"] == "UNKNOWN" and by_slug["u2"]["answered_work_unit_id"] == "re-created",
      "R4/A8 a verdicts answer naming another work unit id is an UNKNOWN row")
vsrc = snap.read_verdicts(VerdictCoord(missing={"u1"}), units(3), 2)
check(next(r for r in vsrc.rows if r["slug"] == "u1")["state"] == "deleted" and vsrc.extra["units_deleted"] == 1,
      "R4/B2 a verdicts 404 the unit's own 404 confirms is a deleted row")
vsrc = snap.read_verdicts(VerdictCoord(missing={"u1"}, misrouted={"u1"}), units(3), 2)
check(next(r for r in vsrc.rows if r["slug"] == "u1")["state"] == "UNKNOWN" and vsrc.extra["units_deleted"] == 0,
      "T-3/PA-7 a verdicts 404 whose own read is a 404 with an empty body stays UNKNOWN")

# R4/A9: the journal's own count moves held-rows; the served count is a recorded floor, never compared
for count, readable in ((1, True), (40, False), (None, False)):
    probe = Universe()
    probe.journal_count = count
    src = snap.read_held_rows(probe.coord_class()(None), 2)
    floor = src.extra.get("served_floor") or {}
    check((src.state == "ok") == readable and "cross_check" not in src.extra and "agree" not in floor
          and floor.get("count") == 1, f"R4/A9 a journal counting {count} at-cap rows beside a 1-row list reads {src.state}")
    probes = floor.get("probes") or {}
    check(floor.get("compared") is False and probes.get("evaluations") == 3
          and probes["first_sent_at"] <= probes["last_sent_at"] and "recorded and not compared" in src.door
          and "cross-check" not in src.door, f"PA-8/R5-1 the served floor records its probe window and is not "
                                             f"compared ({probes})")


class TwoJournals(Universe):
    def get(self, path, params):
        status_, doc = super().get(path, params)
        if path == "/coord/agent-findings" and params.get("topic") == snap.JOURNAL_TOPIC:
            other = dict(doc["findings"][0], finding_id=str(uuid.UUID(int=903)), created_at="2026-12-07 04:00")
            doc = {**doc, "findings": [*doc["findings"], other]}
        return status_, doc


src = snap.read_held_rows(TwoJournals().coord_class()(None), 2)
check(src.state == "UNKNOWN" and any("not every one with a created_at that parses" in r for r in src.reasons),
      "PA-2 two journal rows, one whose created_at does not parse: UNKNOWN, and the reason says not every one parses")


# R14/P-3: a journal held id that is not a uuid is the journal's defect, not coord's answer: UNKNOWN under its own
# cause, and no re-read pass (a REREAD_DELAY wait and a breaker reset) is spent on a read that was never made
class BadHeldId(Universe):
    def get(self, path, params):
        status_, doc = super().get(path, params)
        if path == "/coord/agent-findings" and params.get("topic") == snap.JOURNAL_TOPIC:
            row = copy.deepcopy(doc["findings"][0])
            row["artifact_refs"]["held"] = [{"id": "NOT-A-UUID", "class": "at_cap", "slug": "overlord-tips"}]
            doc = {**doc, "findings": [row]}
        return status_, doc


slept = len(SLEEPS)
src_bad = snap.read_held_rows(BadHeldId().coord_class()(None), 2)
bad_rows = [r for r in src_bad.rows if r.get("held_id") == "NOT-A-UUID"]  # as written: lowercasing is for uuids
check(src_bad.state == "UNKNOWN" and len(bad_rows) == 1 and bad_rows[0].get("cause") == "id_not_uuid"
      and not snap.finding_unanswered(bad_rows[0]) and snap.REREAD_DELAY not in SLEEPS[slept:]
      and src_bad.extra.get("rows_recovered_on_reread") == 0,
      f"R14/P-3 a journal held id that is not a uuid is UNKNOWN (id_not_uuid), recorded as written, and is not "
      f"re-read ({[r.get('held_id') for r in src_bad.rows]}; {bad_rows[:1]}; "
      f"sleeps {SLEEPS[slept:]})")


# R15/PA-1: a held id the journal writes in uppercase is a uuid all the same: read lowercased, as tips' ids are, and
# recorded lowercased, its row ok; a mixed-case list reads every row (R14/P-3 keeps a non-uuid's own cause)
LETTERED_HELD = "abcdefab-cdef-4abc-8def-abcdefabcde1"  # hex letters, so upper() changes it


class UpperHeldId(Universe):
    def __init__(self, ids):
        super().__init__()
        self.held_ids, self.read_ids = ids, []
        self.extra[LETTERED_HELD] = {"finding_id": LETTERED_HELD, "title": "held", "body": "held",
                                     "created_at": "2026-11-29T00:00:00Z"}

    def get(self, path, params):
        if path == "/coord/agent-findings" and "finding_id" in params:
            self.read_ids.append(params["finding_id"])
        status_, doc = super().get(path, params)
        if path == "/coord/agent-findings" and params.get("topic") == snap.JOURNAL_TOPIC:
            row = copy.deepcopy(doc["findings"][0])
            row["artifact_refs"]["held"] = [{"id": i, "class": "at_cap", "slug": "overlord-tips"} for i in self.held_ids]
            row["artifact_refs"]["counts"] = {"held_at_cap": len(self.held_ids)}
            doc = {**doc, "findings": [row]}
        return status_, doc


for held_ids in ([LETTERED_HELD.upper()], [LETTERED_HELD.upper(), str(uuid.UUID(int=1))]):
    upper = UpperHeldId(held_ids)
    src_up = snap.read_held_rows(upper.coord_class()(None), 2)
    expect = sorted(i.lower() for i in held_ids)
    check(src_up.state == "ok" and [r.get("held_id") for r in src_up.rows] == expect
          and all(r.get("state") == "ok" and "cause" not in r for r in src_up.rows)
          and sorted(upper.read_ids) == expect,
          f"R15/PA-1 a held id the journal writes in uppercase is read and recorded lowercased, and its row is ok "
          f"({src_up.state}; {[(r.get('held_id'), r.get('state'), r.get('cause')) for r in src_up.rows]}; "
          f"reads {upper.read_ids})")


class RaisingHeldRead(UpperHeldId):
    def get(self, path, params):
        if path == "/coord/agent-findings" and params.get("finding_id") == LETTERED_HELD:
            raise RuntimeError("the by-id read failed")
        return super().get(path, params)


src_raise = snap.read_held_rows(RaisingHeldRead([LETTERED_HELD.upper()]).coord_class()(None), 2)
check(src_raise.state == "UNKNOWN" and [(r.get("held_id"), r.get("cause")) for r in src_raise.rows]
      == [(LETTERED_HELD, "unanswered")],
      f"R15/PA-1 a held read that raises records the held id lowercased too, its row UNKNOWN (unanswered) "
      f"({[(r.get('held_id'), r.get('cause')) for r in src_raise.rows]})")

# R16/A-1: a held id with a trailing newline is not a uuid (the patterns end in \Z; $ also matches before a trailing
# newline): it is never read, and its row is UNKNOWN (id_not_uuid) with the id recorded as written, in either case
for nl_id in (LETTERED_HELD + "\n", LETTERED_HELD.upper() + "\n"):
    nl = UpperHeldId([nl_id])
    src_nl = snap.read_held_rows(nl.coord_class()(None), 2)
    check(src_nl.state == "UNKNOWN" and [(r.get("held_id"), r.get("cause")) for r in src_nl.rows]
          == [(nl_id, "id_not_uuid")] and nl.read_ids == [],
          f"R16/A-1 a held id with a trailing newline ({nl_id!r}) is never read, and its row is UNKNOWN (id_not_uuid) "
          f"with the id as written ({src_nl.state}; {[(r.get('held_id'), r.get('cause')) for r in src_nl.rows]}; "
          f"reads {nl.read_ids})")

# R16/A-1: every pattern matched against a whole value matches its form, and refuses it with a trailing newline, and
# with another script's digits in place of any one run of the form's digits: one run at a time, so a group that
# spells a digit \d is refused by that group alone, not by a neighbouring group still spelled [0-9]
ARABIC_DIGITS = str.maketrans("0123456789", "".join(chr(0x660 + i) for i in range(10)))  # \d matches; [0-9] does not


def digit_runs_elsewhere(good):
    """The form once per maximal run of ASCII digits in it, with that run alone in Arabic-Indic digits."""
    return [good[:m.start()] + m.group().translate(ARABIC_DIGITS) + good[m.end():] for m in re.finditer(r"[0-9]+", good)]


pattern_cases = [("UUID_RE", snap.UUID_RE, LETTERED_HELD), ("UUID_ANY_CASE_RE", snap.UUID_ANY_CASE_RE, LETTERED_HELD.upper()),
                 ("JWT_RE", snap.JWT_RE, "aaa.bbb.ccc"), ("DATE_RE", snap.DATE_RE, "2026-12-08"),
                 ("RETRY_AFTER_RE", snap.RETRY_AFTER_RE, "30"), ("TS_RE", snap.TS_RE, "2026-12-08T18:39:24.5Z"),
                 ("TS_RE", snap.TS_RE, "2026-12-08T18:39:24+05:30"),
                 ("SNAPSHOT_LINE_RE", snap.SNAPSHOT_LINE_RE,
                  f"snapshot: 2026-12-08 manifest={'0123456789abcdef' * 4} prev={'fedcba9876543210' * 4} rows=2026")]
bad_patterns = [f"{name} on its form {good!r}" for name, rx, good in pattern_cases if not rx.match(good)]
bad_patterns += [f"{name} with a newline" for name, rx, good in pattern_cases if rx.match(good + "\n")]
bad_patterns += [f"{name} on {variant!r}" for name, rx, good in pattern_cases for variant in digit_runs_elsewhere(good)
                 if rx.match(variant)]
variants = {name: len(digit_runs_elsewhere(good)) for name, _, good in pattern_cases}
check(bad_patterns == [] and all(variants[name] for name in ("DATE_RE", "RETRY_AFTER_RE", "TS_RE", "SNAPSHOT_LINE_RE")),
      f"R16/A-1 each whole-value pattern matches its form and refuses it with a trailing newline, and with another "
      f"script's digits in place of any one run of its digits ({bad_patterns}; runs tried {variants})")




RE_PATTERN_CALLS = ("compile", "match", "search", "fullmatch", "sub", "subn", "split", "findall", "finditer")
# re's names that carry no pattern into a pattern function: its flags, its types, its error and escape.
RE_PLAIN_ATTRS = ("A", "ASCII", "I", "IGNORECASE", "L", "LOCALE", "M", "MULTILINE", "NOFLAG", "S", "DOTALL", "U",
                  "UNICODE", "X", "VERBOSE", "RegexFlag", "Pattern", "Match", "error", "escape")
# The modules the source may import. Each holds re, within three modules of it, only under an attribute the reader
# refuses (R20/A3 checks it, below); a module not named here is refused until it is read the same way and added.
KNOWN_IMPORTS = ("__future__", "argparse", "base64", "collections.abc", "concurrent.futures", "contextlib", "datetime",
                 "gzip", "hashlib", "http.client", "json", "math", "os", "random", "re", "shutil", "ssl", "subprocess", "sys",
                 "tempfile", "threading", "time", "typing", "urllib.parse", "zlib")
# The names through which source reaches a module, or a module's attribute, by a value this reader cannot follow
# (compile, with type(<a function>) or exec, runs source text).
DYNAMIC_NAMES = ("__import__", "__builtins__", "eval", "exec", "globals", "vars", "locals", "compile")
# The same reflection reached as an attribute of a module this reader admits (gzip.builtins.getattr,
# sys._getframe().f_globals, 3.15's concurrent.futures.interpreter.traceback.importlib.import_module): each of these
# names, and each in DYNAMIC_NAMES but compile (re.compile is a pattern function), is refused as an attribute too.
REFLECTIVE_ATTRS = tuple(name for name in DYNAMIC_NAMES if name != "compile") + (
    "getattr", "builtins", "importlib", "import_module", "operator", "attrgetter", "methodcaller", "resolve_name",
    "_getframe", "f_globals", "f_locals", "f_builtins", "f_back", "meta_path", "find_spec", "load_module",
    "exec_module")


def refused_attr(name):
    """Whether source may not name an attribute <name>: one of whose words (the name without its leading and trailing
    underscores, split at the underscores within it) is re or sys, which covers every name under which a module
    reachable from KNOWN_IMPORTS holds re under CPython 3.11 to 3.15 (re; _re, argparse's; stdlib_re, typing's under
    3.11 and 3.12) and sys under another name (argparse's _sys); modules (os.sys.modules); a name REFLECTIVE_ATTRS
    holds; and a name with two leading and trailing underscores other than __name__ (a module's __dict__, a function's
    __globals__, builtins' __import__)."""
    words = name.strip("_").split("_")
    return ("re" in words or "sys" in words or name == "modules" or name in REFLECTIVE_ATTRS
            or (name.startswith("__") and name.endswith("__") and name != "__name__"))


def source_patterns(path):
    """(name, call, pattern) for each call into re that takes a pattern (RE_PATTERN_CALLS) in <path>, the pattern read
    as the first argument or as pattern=, and None when it is not a str literal (a name, a concatenation, an f-string,
    another pattern's .pattern); the name is the one an assignment gives the call, else the call and its line. Then
    each use of the source's syntax by which <path> could reach re without this reader seeing the pattern, read as an
    allowlist: the name re may appear only as `import re` binds it and as the value of re.<f>, where <f> is a pattern
    function called there or a name RE_PLAIN_ATTRS holds, so an alias of any kind (`m = re`, a default, a walrus, an
    argument), re.__dict__ and re._compile are refused; nothing else may bind the name re; a module may be imported
    only when KNOWN_IMPORTS names it (so no builtins, importlib or operator is imported), and re and sys only as
    `import re` and `import sys`; no attribute refused_attr() refuses may be named, by syntax or as getattr's str
    literal (so builtins, importlib, operator, a frame's globals and the reflective builtins are not reached as another
    module's attributes either); getattr may be named only as the callee of a call, with a str literal for its
    attribute and with neither re nor sys as its object; and none of the builtins DYNAMIC_NAMES names. It reads the
    source's syntax, so it refuses these forms and no others: what a module outside re does with a pattern handed to
    it is not read, and nor is reflection through a name neither list holds. It guards against reaching re by
    accident, and is no sandbox against doing so on purpose: a call into an admitted module that compiles a pattern
    on the caller's behalf (typing.get_type_hints on a string annotation, pickle.loads, codeop, a builtins module
    reached under another name) is outside what syntax can show, and a review of the source is what refuses it."""
    tree = ast.parse(open(path, encoding="utf-8").read())
    parent = {id(child): node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    names = {id(node.value): node.targets[0].id for node in ast.walk(tree)
             if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)}
    found = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name) and node.func.value.id == "re"
                and node.func.attr in RE_PATTERN_CALLS):
            continue
        arg = node.args[0] if node.args else next((k.value for k in node.keywords if k.arg == "pattern"), None)
        literal = arg.value if isinstance(arg, ast.Constant) and isinstance(arg.value, str) else None
        found.append((names.get(id(node), f"re.{node.func.attr} at line {node.lineno}"), node.func.attr, literal))
    callees = {id(node.func) for node in ast.walk(tree) if isinstance(node, ast.Call)}
    unseen = []
    for node in ast.walk(tree):
        line = getattr(node, "lineno", None) or getattr(parent.get(id(node)), "lineno", "?")
        if isinstance(node, ast.Name) and node.id == "re":
            up = parent.get(id(node))
            if not (isinstance(up, ast.Attribute) and up.value is node
                    and (up.attr in RE_PLAIN_ATTRS or (up.attr in RE_PATTERN_CALLS and id(up) in callees))):
                unseen.append(f"re used other than as re.<pattern function>(...) or re.<a name RE_PLAIN_ATTRS holds> "
                              f"at line {line}")
        elif (isinstance(node, ast.arg) and node.arg == "re"
              or isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.ExceptHandler))
              and node.name == "re"
              or isinstance(node, (ast.Global, ast.Nonlocal)) and "re" in node.names
              or isinstance(node, (ast.MatchAs, ast.MatchStar)) and node.name == "re"
              or isinstance(node, ast.MatchMapping) and node.rest == "re"
              or isinstance(node, ast.alias) and node.asname == "re" and node.name != "re"):
            unseen.append(f"the name re bound other than by `import re` at line {line}")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name not in KNOWN_IMPORTS:
                    unseen.append(f"an import of {alias.name}, which KNOWN_IMPORTS does not name, at line {line}")
                elif alias.name in ("re", "sys") and alias.asname:
                    unseen.append(f"an import of {alias.name} other than `import {alias.name}` at line {line}")
        elif isinstance(node, ast.ImportFrom):
            module = "." * node.level + (node.module or "")
            if module not in KNOWN_IMPORTS:
                unseen.append(f"a from-import of {module}, which KNOWN_IMPORTS does not name, at line {line}")
            elif module in ("re", "sys"):
                unseen.append(f"a from-import of {module} at line {line}")
            elif any(alias.name == "re" for alias in node.names):
                unseen.append(f"a name re imported from {module} at line {line}")
        elif isinstance(node, ast.Attribute) and refused_attr(node.attr):
            unseen.append(f"an attribute named {node.attr} at line {line}")
        elif isinstance(node, ast.Name) and node.id == "getattr" and id(node) not in callees:
            unseen.append(f"getattr named other than as the callee of a call at line {line}")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "getattr":
            if (node.args and isinstance(node.args[0], ast.Name) and node.args[0].id == "sys"
                    or len(node.args) < 2 or not isinstance(node.args[1], ast.Constant)
                    or not isinstance(node.args[1].value, str) or refused_attr(node.args[1].value)):
                unseen.append(f"getattr on sys, or naming its attribute other than by a str literal, or naming one "
                              f"refused_attr() refuses, at line {line}")
        elif isinstance(node, ast.Name) and node.id in DYNAMIC_NAMES:
            unseen.append(f"{node.id} at line {line}")
    return found, unseen


# R19/C1: each form source_patterns names is refused, and plain use is not. One snippet per form, each beside a pattern
# this reader would otherwise pass.
REACHES = {
    "alias": "import re as r2\nX = r2.compile(r'^a\\Z')\n",
    "from-import": "from re import compile\nX = compile(r'^a\\Z')\n",
    "non-callee": "import re\nrc = re.compile\nX = rc(r'^a\\Z')\n",
    "getattr-re": "import re\nX = getattr(re, 'compile')(r'^a\\Z')\n",
    "__import__": "X = __import__('re').compile(r'^\\d+$')\n",
    "importlib": "import importlib\nX = importlib.import_module('re').compile(r'^\\d+$')\n",
    "from-importlib": "from importlib import import_module\nX = import_module('re').compile(r'^\\d+$')\n",
    "sys.modules": "import sys\nX = sys.modules['re'].compile(r'^\\d+$')\n",
    "sys-alias": "import sys as s\nX = s.modules['re'].compile(r'^\\d+$')\n",
    "from-sys": "from sys import modules\nX = modules['re'].compile(r'^\\d+$')\n",
    "getattr-sys": "import sys\nX = getattr(sys, 'modules')['re'].compile(r'^\\d+$')\n",
    "getattr-name": "import json\nn = 're'\nX = getattr(json.decoder, n).compile(r'^\\d+$')\n",
    "getattr-literal-re": "import json\nX = getattr(json.decoder, 're').compile(r'^\\d+$')\n",
    "attribute-re": "import json\nX = json.decoder.re.compile(r'^\\d+$')\n",
    "from-other-re": "from json.decoder import re as r3\nX = r3.compile(r'^\\d+$')\n",
    "eval": "X = eval('__imp' + 'ort__(\"re\")').compile(r'^\\d+$')\n",
    "exec": "exec('import re as r4')\n",
    "globals": "import re\nX = globals()['re'].compile(r'^\\d+$')\n",
    "vars": "import re\nX = vars()['re'].compile(r'^\\d+$')\n",
    "locals": "import re\nX = locals()['re'].compile(r'^\\d+$')\n",
    # R20/A3: the allowlist's own forms, the reviewer's first among them
    "alias-assign": "import re\nm = re\nX = m.compile(r'^\\d+$')\n",
    "walrus": "import re\nX = (m := re).compile(r'^\\d+$')\n",
    "default-arg": "import re\ndef f(m=re):\n    return m.compile(r'^\\d+$')\n",
    "call-arg": "import re\ndef f(m):\n    return m.compile(r'^\\d+$')\nX = f(re)\n",
    "re-dict": "import re\nX = re.__dict__['compile'](r'^\\d+$')\n",
    "re-private": "import re\nX = re._compile(r'^\\d+$', 0)\n",
    "getattr-alias": "import re\ng = getattr\nX = g(re, 'compile')(r'^\\d+$')\n",
    "builtins": "import builtins\nX = builtins.__import__('re').compile(r'^\\d+$')\n",
    "__builtins__": "X = __builtins__.__import__('re').compile(r'^\\d+$')\n",
    "private-re": "import argparse\nX = argparse._re.compile(r'^\\d+$')\n",
    # R21/A2: the name typing holds re under in CPython 3.11 and 3.12
    "stdlib-re": "import typing\nX = typing.stdlib_re.compile(r'^\\d+$')\n",
    "attribute-sys": "import os\nX = os.sys.modules['re'].compile(r'^\\d+$')\n",
    "dunder-dict": "import json\nX = json.__dict__['decoder'].__dict__['re'].compile(r'^\\d+$')\n",
    "func-globals": "def f():\n    pass\nX = f.__globals__['re'].compile(r'^\\d+$')\n",
    "getattr-private": "import argparse\nX = getattr(argparse, '_re').compile(r'^\\d+$')\n",
    "getattr-not-str": "import json\nX = getattr(json, 3)\n",
    "param-re": "def f(re):\n    return re.compile(r'^\\d+$')\n",
    "def-re": "def re():\n    pass\n",
    "except-re": "try:\n    pass\nexcept Exception as re:\n    pass\n",
    "import-as-re": "import json as re\nX = re.decoder\n",
    "global-re": "def f():\n    global re\n",
    "match-re": "match 1:\n    case re:\n        pass\n",
    "unknown-import": "import operator\nX = operator.attrgetter('compile')\n",
    "relative-import": "from . import thing\n",
    "frame-globals": "import sys\nX = sys._getframe().f_globals['re'].compile(r'^\\d+$')\n",
    "builtins-vars": "import gzip, json\nX = gzip.builtins.vars(json.decoder)['re'].compile(r'^\\d+$')\n",
    "builtins-getattr": "import gzip, json\nX = gzip.builtins.getattr(json.decoder, 'r' + 'e').compile(r'^\\d+$')\n",
    "builtins-eval": "import subprocess\nX = subprocess.builtins.eval(\"__import__('re')\").compile(r'^\\d+$')\n",
    "private-sys": "import argparse\nX = argparse._sys._getframe().f_back\n",
    "attr-importlib": "import concurrent.futures\nX = concurrent.futures.interpreter.traceback.importlib.import_module('r' + 'e')\n",
    "compile-builtin": "def f():\n    pass\nX = type(f)(compile('import re', 'x', 'exec'), {})\n",
    # R23/PA5: the sys-word rule and modules, each alone
    "sys-word": "import argparse\nX = argparse._sys\n",
    "modules-alone": "import json\nX = json.modules\n",
}
# R23/PA5: each name the source may not name as an attribute, as the one refused name of its snippet, so that
# dropping any one of them from REFLECTIVE_ATTRS turns this check red (a snippet naming two refused names would stay
# refused without either), except __import__ and __builtins__, which refused_attr()'s dunder rule refuses as well. The names are listed here, not read from REFLECTIVE_ATTRS, which a dropped name would leave
# out of this list as well; the check below them refuses a REFLECTIVE_ATTRS that holds a name this list does not.
ONE_NAME_FORMS = ('__import__', '__builtins__', 'eval', 'exec', 'globals', 'vars', 'locals', 'getattr', 'builtins',
                  'importlib', 'import_module', 'operator', 'attrgetter', 'methodcaller', 'resolve_name',
                  '_getframe', 'f_globals', 'f_locals', 'f_builtins', 'f_back', 'meta_path', 'find_spec',
                  'load_module', 'exec_module')
REACHES.update({f"attr-{name}": f"import json\nX = json.{name}\n" for name in ONE_NAME_FORMS})
missed = []
for form, source in REACHES.items():
    with open(os.path.join(TMP, "reach.py"), "w", encoding="utf-8") as fh:
        fh.write(source)
    if not source_patterns(os.path.join(TMP, "reach.py"))[1]:
        missed.append(form)
with open(os.path.join(TMP, "reach.py"), "w", encoding="utf-8") as fh:
    fh.write("import re\nimport sys\nX = re.compile(r'^a\\Z', re.IGNORECASE)\nY = getattr(sys.stdout, 'encoding', None)\n"
             "def f(m: re.Match) -> str:\n    return m.group(0)\nZ = __name__\n")
plain = source_patterns(os.path.join(TMP, "reach.py"))
unformed = sorted(set(REFLECTIVE_ATTRS) - set(ONE_NAME_FORMS))
missed += [f"no one-name form for {name}" for name in unformed]
check(missed == [] and plain == ([("X", "compile", "^a\\Z")], []),
      f"R19/C1 source_patterns refuses each of the {len(REACHES)} forms of reaching re it names, and plain use of re "
      f"and sys none (forms it missed: {missed}; plain use read {plain})")

# R20/A3 and R21/A2, A3: KNOWN_IMPORTS is an allowlist only while each module it names, and each module reachable from
# them through module attributes, holds re under no attribute the reader admits, under the Python that runs this
# suite (the one the weekly run's take then runs under). Walk them breadth-first and without a bound, so each module is
# read however deep it lies, for an attribute whose value is re.


def attributes(module, unreadable):
    """Each (name, value) of <module>'s attributes, as source reading them gets them: through getattr, which resolves
    a lazy import (CPython 3.15 keeps one in the module's __dict__ as an object that is no module until a read of its
    name resolves it, importing what it names). A name whose read raises is added to <unreadable> and left out: no
    source reaches anything through it."""
    for name in list(vars(module)):
        try:
            yield name, getattr(module, name)
        except Exception:
            unreadable.append(f"{getattr(module, '__name__', '?')}.{name}")


def module_walk():
    """One breadth-first walk from KNOWN_IMPORTS through module attributes: (each <module path>.<attribute> holding
    re, the ids of the modules read, the attributes whose read raised)."""
    holders, walked, unreadable = [], set(), []
    frontier = collections.deque((name, importlib.import_module(name)) for name in KNOWN_IMPORTS if name != "re")
    while frontier:
        where, module = frontier.popleft()
        if id(module) in walked or module is re:
            continue
        walked.add(id(module))
        for attr, value in attributes(module, unreadable):
            if value is re:
                holders.append(f"{where}.{attr}")
            elif isinstance(value, type(re)):
                frontier.append((f"{where}.{attr}", value))
    return holders, walked, unreadable


# A walk's reads can import modules (each lazy import it resolves), and a submodule imported so becomes an attribute of
# its package, which the walk may have read already. So the walk runs again until one whole walk imports nothing: that
# walk read the module graph as it stands, every module reachable included.
walks = 0
while True:
    walks += 1
    imported = len(sys.modules)
    held, seen_modules, unreadable = module_walk()
    if len(sys.modules) == imported:
        break
admitted = [path for path in held if not refused_attr(path.rsplit(".", 1)[1])]
check(held and admitted == [],
      f"R21/A2 each module reachable from KNOWN_IMPORTS through module attributes holds re only under an attribute "
      f"refused_attr() refuses, under Python {sys.version.split()[0]} ({len(held)} holders across "
      f"{len(seen_modules)} modules, in the last of {walks} walk(s), {len(unreadable)} attribute(s) unreadable; "
      f"admitted: {admitted[:5]})")


def reachable(module, found):
    """The ids of every module reachable from <module> through module attributes, re excepted, added to <found>: a
    second walk, recursive, reading each attribute itself rather than through attributes(), which the breadth-first one
    above must match, so that it is known to have read every module its check names."""
    if module is re or id(module) in found:
        return found
    found.add(id(module))
    for name in list(vars(module)):
        try:
            value = getattr(module, name)
        except Exception:
            continue
        if isinstance(value, type(re)):
            reachable(value, found)
    return found


everywhere = set()
for name in KNOWN_IMPORTS:
    if name != "re":
        reachable(importlib.import_module(name), everywhere)
check(seen_modules == everywhere,
      f"R21/A3 that walk reads every module reachable from KNOWN_IMPORTS through module attributes, however deep "
      f"({len(seen_modules)} walked, {len(everywhere)} reachable)")

# On Windows the bash is the one installed with git, never the System32 (WSL) one a bare name finds.
with tempfile.TemporaryDirectory() as git_root:
    for parts in (("cmd", "git.exe"), ("bin", "bash.exe")):
        os.makedirs(os.path.join(git_root, parts[0]))
        open(os.path.join(git_root, *parts), "w").close()
    real_os, real_shutil = snap.os, snap.shutil
    try:
        snap.shutil = types.SimpleNamespace(which=lambda name: os.path.join(git_root, "cmd", "git.exe"))
        picked = []
        for os_name in ("nt", "posix"):
            snap.os = types.SimpleNamespace(name=os_name, path=os.path)
            picked.append(snap.bash())
    finally:
        snap.os, snap.shutil = real_os, real_shutil
    check(picked == [os.path.join(git_root, "bin", "bash.exe"), "bash"],
          f"bash() takes git's bash on Windows and the bare name elsewhere ({picked})")

# R17/PA-3 and R18/A5: the rule the procedure's comment states, read from its source, so a pattern added later is held
# to it: every pattern it gives re in a call this reader reads is a literal, none ends in $ or spells a digit \d, and
# every pattern it compiles or matches against a whole value ends in \Z; and the source reaches re by none of the other
# forms source_patterns names (R19/C1). WARNING_HEAD_RE is the one prefix match; a fullmatch is whole by its call, and
# a search pattern is not whole-value.
src_patterns, src_unseen = source_patterns(SCRIPT)
src_bad = [f"{name}'s pattern is not a literal" for name, _, pattern in src_patterns if pattern is None] + src_unseen
literal_patterns = [(name, call, pattern) for name, call, pattern in src_patterns if pattern is not None]
src_bad += [f"{name} spells a digit \\d" for name, _, pattern in literal_patterns if "\\d" in pattern]
src_bad += [f"{name} ends in $" for name, _, pattern in literal_patterns if pattern.endswith("$")]
src_bad += [f"{name} does not end in \\Z" for name, call, pattern in literal_patterns
            if call in ("compile", "match") and name != "WARNING_HEAD_RE" and not pattern.endswith("\\Z")]
src_names = {name for name, _, _ in src_patterns}
check(snap.UUID_ANY_CASE_RE.pattern == snap.UUID_RE.pattern and bool(snap.UUID_ANY_CASE_RE.flags & re.IGNORECASE)
      and not snap.UUID_RE.flags & re.IGNORECASE,
      "R19/A3 UUID_ANY_CASE_RE is UUID_RE's pattern with case ignored: its literal equals UUID_RE's, and it alone "
      "carries re.IGNORECASE")
check(src_bad == [] and {"JWT_RE", "UUID_RE", "UUID_ANY_CASE_RE", "DATE_RE", "RETRY_AFTER_RE", "SNAPSHOT_LINE_RE",
                         "TS_RE", "WARNING_HEAD_RE"} <= src_names
      and any(call == "match" and pattern.startswith("^chain: ") for _, call, pattern in literal_patterns),
      f"R17/PA-3 and R18/A5 every pattern snapshot.py gives re in a call this reader reads is a literal, none spells a "
      f"digit \\d or ends in $, and each it compiles or matches against a whole value ends in \\Z, WARNING_HEAD_RE the "
      f"one prefix match; and it reaches re by none of the other forms source_patterns names ({src_bad}; "
      f"{len(src_patterns)} patterns read)")


# R4/A10: a null authored_at coord has filled since is a heal, said so; any other change FAILs
class HealedCoord:
    def __init__(self, authored, updated="2026-12-03T00:00:00Z"):
        self.authored, self.updated = authored, updated

    def get(self, path, params=None, door=None, final=None):
        return 200, {"work_unit": {"id": "x", "slug": "s", "authored_at": self.authored,
                                   "created_at": "2026-12-01T00:00:00Z", "updated_at": self.updated}}


then_null = {**then_unit, "authored_at": None}
verdict_h, line_h = snap.compare_unit(HealedCoord("2026-12-01T00:00:00Z"), "s", then_null)
check(verdict_h == "PASS" and "coord has since filled it" in line_h, "R4/A10 a null authored_at filled since is a heal: PASS, and said")
check(snap.compare_unit(HealedCoord(None), "s", then_null)[0] == "PASS", "R4/A10 null then and null now match")
verdict_m, line_m = snap.compare_unit(HealedCoord("2026-12-02T00:00:00Z"), "s", then_unit)
check(verdict_m == "PASS" and "moved from" in line_m and "allows" in line_m,
      "PA-6 a date replaced by another date PASSes, and says so: an explicit upsert value replaces a stored one")
check(snap.compare_unit(HealedCoord("2026-12-02T00:00:00Z"), "s", {**then_unit, "authored_at": "junk"})[0] == "FAIL",
      "PA-6 an authored_at the snapshot read that was not a timestamp FAILs")
verdict_g, line_g = snap.compare_unit(HealedCoord("2026-12-01T00:00:00Z"), "s", {**then_unit, "id": "y"})
check(verdict_g == "FAIL" and "id DIFFER" in line_g, "PA-6 id, slug and created_at still decide: another id FAILs")


class GoneCoord:
    def __init__(self, body):
        self.body = body

    def get(self, path, params=None, door=None, final=None):
        return 404, self.body


check(snap.compare_unit(GoneCoord(dict(COORD_404)), "s", then_unit)[0] == "NOTE"
      and snap.compare_unit(GoneCoord({"error": "Not Found"}), "s", then_unit)[0] == "UNREADABLE"
      and snap.compare_unit(GoneCoord(""), "s", then_unit)[0] == "UNREADABLE",
      "PA-7 verify reads a 404 as a deletion only with coord's not-found body, else UNREADABLE")
calls: list = []
capped = snap.compare_sample(list(range(100)), lambda item: (calls.append(item), ("NOTE", f"x {item}"))[1], "units")
check(len(calls) == snap.SAMPLE_SIZE + 1 and capped[-1][0] == "UNREADABLE" and "not walked" in capped[-1][1],
      f"PA-7 more than {snap.SAMPLE_SIZE} NOTEs in one pool is UNREADABLE, and the pool is not walked ({len(calls)} reads)")
check(snap.compare_unit(HealedCoord(None), "s", then_unit)[0] == "FAIL", "R4/A10 a date that became null FAILs")
check(snap.compare_unit(HealedCoord("not a time"), "s", then_null)[0] == "FAIL",
      "R4/A10 a null that became a non-timestamp FAILs")

# R4/A11: the date is the run's UTC date, and a chain runs forward in time
args11 = take_args(out=os.path.join(TMP, "a11", "2026-12-06"), date="2026-12-06")
TODAY[0] = "2026-12-07"
rc, _, err = quiet(snap.cmd_take, args11)
check(rc == 2 and "not the UTC date this run starts on (2026-12-07)" in err and not os.path.exists(os.path.join(TMP, "a11")),
      "R4/A11 take refuses a --date that is not the run's UTC date, before any read")
rc, m15, err = take(world, os.path.join(TMP, "s15", "2026-12-13"), first=False, prev_dir=s2, date="2026-12-13")
check(rc == 2 and m15 is None and "not later than the previous snapshot's 2026-12-14" in err,
      "R4/A11 take refuses a --date not later than the previous snapshot's")
early = os.path.join(TMP, "a11-early", "2026-12-10")
rewrite_manifest(s1, early, lambda m: m.update(date="2026-12-10", prev=snap.sha256(open(os.path.join(s2, "manifest.json"), "rb").read())))
rc, _, err = status(os.path.join(TMP, "STATUS.2.md"), os.path.join(TMP, "STATUS.a11.md"), early, root=repo)
check(rc == 2 and "not later than the last STATUS snapshot 2026-12-14" in err,
      f"R4/A11 status refuses a line not dated later than the last ({err.strip()[-160:]})")
ooo_repo = new_repo("ooo-repo")
pa = rewrite_manifest(s1, os.path.join(TMP, "ooo", "2026-12-14"), lambda m: m.update(date="2026-12-14"))
sha_a = snap.sha256(open(pa, "rb").read())
pb = rewrite_manifest(s1, os.path.join(TMP, "ooo", "2026-12-07"), lambda m: m.update(prev=sha_a))
status_ooo = write(os.path.join(TMP, "STATUS.ooo.md"), status_text(pa, pb))
publish(ooo_repo, os.path.dirname(pa), "2026-12-14", status_ooo)
publish(ooo_repo, os.path.dirname(pb), "2026-12-07", status_ooo)
rc, lines = verify(world, ooo_repo, date="2026-12-07")
check(rc == 1 and any(line.startswith("FAIL STATUS 2026-12-07 follows 2026-12-14") for line in lines),
      "R4/A11 verify FAILs snapshot lines out of date order")

# R4/A12 and E4 (X4, X5): status verifies the chain it extends, and refuses a broken one
rc, _, err = status(os.path.join(TMP, "STATUS.1.md"), os.path.join(TMP, "STATUS.a12.md"), s2)
check(rc == 2 and "give --root" in err and not os.path.exists(os.path.join(TMP, "STATUS.a12.md")),
      "R4/A12 status with an earlier snapshot line and no --root is refused: it cannot verify the chain")
tamper_repo = new_repo("a12-repo")
publish(tamper_repo, s1, "2026-12-07", os.path.join(TMP, "STATUS.1.md"))
tm = os.path.join(tamper_repo, "ledgers/horizon/snapshots/2026-12-07/manifest.json")
write(tm, open(tm).read().replace('"plan"', '"plan" ', 1))
git(tamper_repo, "commit", "-q", "-am", "tamper with the first manifest")
rc, _, err = status(os.path.join(TMP, "STATUS.1.md"), os.path.join(TMP, "STATUS.a12b.md"), s2, root=tamper_repo)
check(rc == 2 and "does not verify" in err and "hashes to" in err,
      "R4/A12 status refuses when an earlier manifest at --ref is not the one its line names")
st1 = open(os.path.join(TMP, "STATUS.1.md")).read()
first = next(line for line in st1.splitlines() if line.startswith("snapshot: "))
broken = write(os.path.join(TMP, "STATUS.broken.md"), st1.replace(first, first.replace("prev=none", "prev=" + "e" * 64)))
rc, _, err = status(broken, os.path.join(TMP, "STATUS.x4.md"), s2, root=repo)
check(rc == 2 and "the first line's prev must be none" in err, "R4/E4 (X4) status refuses a STATUS.md whose prev links break")
wrong_prev = os.path.join(TMP, "x5", "2026-12-14")
rewrite_manifest(s2, wrong_prev, lambda m: m.update(prev="d" * 64))
rc, _, err = status(os.path.join(TMP, "STATUS.1.md"), os.path.join(TMP, "STATUS.x5.md"), wrong_prev, root=repo)
check(rc == 2 and "does not equal the last STATUS snapshot" in err,
      "R4/E4 (X5) status refuses a manifest whose prev is not the last line's manifest")

# R4/A13: the body digest tells null, "", a string, and other types apart
digests = {snap.body_digest({"body": b}) for b in (None, "", "null", 0, [], "b")}
check(len(digests) == 6 and snap.body_digest({}) == snap.body_digest({"body": None}),
      'R4/A13 the body digest tells null, "", "null", 0, [] and text apart')
check(isinstance(snap.body_digest({"body": "\ud800 lone"}), str), "R4/A13 a body holding a lone surrogate hashes, not raises")

# R4/D1: a CRLF STATUS.md reads as its lines, in status, --prev-root and verify
crlf_in = os.path.join(TMP, "STATUS.crlf.md")
with open(crlf_in, "w", encoding="utf-8", newline="") as fh:
    fh.write(open(os.path.join(TMP, "STATUS.1.md"), encoding="utf-8").read().replace("\n", "\r\n"))
rc, _, err = status(crlf_in, os.path.join(TMP, "STATUS.crlf.out.md"), s2, root=repo)
crlf_out = open(os.path.join(TMP, "STATUS.crlf.out.md"), "rb").read() if rc == 0 else b""
check(rc == 0 and b"\r" not in crlf_out and crlf_out.count(b"\nsnapshot: ") == 2,
      f"R4/D1 status reads a CRLF STATUS.md and writes \\n alone ({err.strip()[-160:]})")
crlf_repo = new_repo("crlf-repo")
publish(crlf_repo, s1, "2026-12-07", crlf_in)
with tempfile.TemporaryDirectory(dir=TMP) as dest:
    dirs, why = snap.fetch_prev(crlf_repo, "HEAD", PINNED, dest)
check(len(dirs) == 1, f"R4/D1 --prev-root reads the snapshot line of a CRLF STATUS.md ({why})")
rc, lines = verify(world, crlf_repo)
check(rc == 0, f"R4/D1 verify reads a CRLF STATUS.md (exit {rc}; {[x for x in lines if not x.startswith('PASS')][:3]})")

# R16/A-1: verify reads the chain line's count in ASCII digits only: "\u0661" (Arabic-Indic one), which \d matched and
# int() reads as 1, is a malformed chain line
status_1 = open(os.path.join(TMP, "STATUS.1.md"), encoding="utf-8").read()
digits_in = write(os.path.join(TMP, "STATUS.digits.md"), status_1.replace("chain: 1 snapshots", "chain: \u0661 snapshots"))
digits_repo = new_repo("chain-digits-repo")
publish(digits_repo, s1, "2026-12-07", digits_in)
rc, lines = verify(world, digits_repo)
check("chain: 1 snapshots" in status_1 and rc != 0 and any(x.startswith("FAIL chain line 'chain: \u0661") for x in lines),
      f"R16/A-1 verify fails a chain line whose count is not in ASCII digits (exit {rc}; "
      f"{[x for x in lines if not x.startswith('PASS')][:2]})")

# R4/D2: a refused $COORD_DEVICE_JWT is passed over for the rest of the run, until it changes
tok_env2 = fake_jwt(tenant_id=T1, device_id=D1, jti="env2")
tok_env3 = fake_jwt(tenant_id=T1, device_id=D1, jti="env3")
write_token(tok_file)
os.environ["COORD_DEVICE_JWT"] = tok_env2
try:
    SCRIPTED.update(statuses=[401], default=200, tokens=[])
    before = len(SLEEPS)
    refusing = RealCoord(snap.Credential(), base="http://127.0.0.1:1")
    for _ in range(3):
        refusing.get("/y", door="verdicts")
    check(SCRIPTED["tokens"] == [tok_env2, tok_file, tok_file, tok_file] and SLEEPS[before:].count(1.0) == 1,
          f"R4/D2 one 401 on $COORD_DEVICE_JWT: the file's token from then on, one wait ({len(SCRIPTED['tokens'])} sent)")
    os.environ["COORD_DEVICE_JWT"] = tok_env3
    SCRIPTED.update(tokens=[])
    refusing.get("/y", door="verdicts")
    check(SCRIPTED["tokens"] == [tok_env3], "R4/D2 a changed $COORD_DEVICE_JWT is tried again")
finally:
    os.environ.pop("COORD_DEVICE_JWT")
    write_token(fake_jwt(tenant_id=T1, device_id=D1))

# R4/D3: a manifest of another schema is refused, not misjudged
old_schema = os.path.join(TMP, "d3", "2026-12-07")
path = rewrite_manifest(s1, old_schema, lambda m: m.update(schema="horizon-snapshot/1"))
rc, _, err = status("new", os.path.join(TMP, "STATUS.d3.md"), old_schema)
check(rc == 2 and "'horizon-snapshot/1'" in err and f"implements {snap.SCHEMA}" in err,
      "R4/D3 status refuses a manifest of another schema")
d3_repo = new_repo("d3-repo")
publish(d3_repo, old_schema, "2026-12-07", write(os.path.join(TMP, "STATUS.d3v.md"), status_text(path)))
rc, lines = verify(world, d3_repo)
check(rc == 2 and any(line.startswith("UNREADABLE the manifest is schema 'horizon-snapshot/1'") for line in lines)
      and not any(line.startswith("FAIL") for line in lines),
      f"R4/D3 verify cannot judge a manifest of another schema: UNREADABLE, exit 2 ({rc})")
try:
    snap.load_prev([old_schema])
    check(False, "R4/D3 take refuses to chain onto a manifest of another schema")
except ValueError as exc:
    check("chains onto" in str(exc), "R4/D3 take refuses to chain onto a manifest of another schema")

# R4/E3 (B14): an entry reading ok whose card rule fails is not core_whole
real_read_citations = snap.read_citations


def ok_but_breaker_open(coord_, units_, workers, mcp_workers):
    src_, repos_ = real_read_citations(coord_, units_, workers, mcp_workers)
    src_.state, src_.reasons = "ok", []
    src_.extra["card_breaker_open"] = True
    return src_, repos_


snap.read_citations = ok_but_breaker_open
try:
    rc, m16, err = take(world, os.path.join(TMP, "s16", "2026-12-07"))
finally:
    snap.read_citations = real_read_citations
check(m16["files"]["citations"]["state"] == "ok" and "citations" not in m16["sources_readable"]["core_whole"]
      and m16["state"] == "UNKNOWN", "R4/E3 (B14) a citations entry reading ok whose card rule fails is not core_whole")

# R4/E4 (X2, X6): the breaker state must be recorded, and a citations entry must match its file
no_breaker = dict(files_with()["citations"])
del no_breaker["detail_card_breaker_open"]
state, reasons = state_with(files_with(citations=no_breaker))
check(state == "UNKNOWN" and any("does not record the card breaker's state" in r for r in reasons),
      "R4/E4 (X2) a citations entry that does not record the card breaker's state is not whole")
src = cite(UnitCoord())
check(any("distinct_prs 3 in the file" in p
          for p in snap.recount("citations", {**entry_of(src), "detail_distinct_prs": 2}, src.rows)),
      "R4/E4 (X6) recount refuses a citations entry whose counts disagree with its file")

# PA-3: an attempt walks twice; a unit one walk skipped while another was inserted is caught by the slugs
class WalkCoord:
    """Scripted work-unit reads: each overview read answers the next count, each walk the next slugs
    (None: the page fails)."""

    def __init__(self, overviews, walks):
        self.overviews, self.walks = list(overviews), list(walks)

    def get(self, path, params=None, door=None, final=None):
        if path == "/coord/agent-work-units/overview":
            return 200, {"row_count": self.overviews.pop(0)}
        slugs = self.walks.pop(0)
        if slugs is None:
            return 503, {"error": "down"}
        return 200, {"work_units": [{"slug": s, "id": s} for s in slugs], "next_cursor": None}


skipped = ["u0", "u1", "u2", "u3", "u4", "u9"]  # u5 skipped (its key moved behind the cursor), u9 inserted
whole = ["u0", "u1", "u2", "u3", "u5", "u9"]
wsrc = quiet(snap.read_work_units, WalkCoord([6, 6, 6, 6], [skipped, whole, whole, whole]))[0]
attempts = wsrc.extra["reconciliation"]
check(wsrc.state == "ok" and len(attempts) == 2 and [r["slug"] for r in wsrc.rows] == whole
      and "not both exactly" in snap.attempt_problem(attempts[0], 6, snap.slug_digest([{"slug": s} for s in skipped]))
      and snap.reconciliation_problem({"rows": 6, **{f"detail_{k}": v for k, v in wsrc.extra.items()}}) is None,
      "PA-3 a skip offset by an insert keeps the count, and the second walk's other slugs refuse the attempt")
wsrc = quiet(snap.read_work_units, WalkCoord([6, 6, 6, 6], [None, whole, whole]))[0]
attempts = wsrc.extra["reconciliation"]
check(wsrc.state == "ok" and len(attempts[0]["walks"]) == 1 and attempts[0]["walks"][0]["walk_error"] is not None
      and len(attempts[1]["walks"]) == 2, "PA-3 a first walk that stops ends its attempt; the next attempt walks twice")
wsrc = quiet(snap.read_work_units, WalkCoord([6] * 6, [skipped, whole] * 3))[0]
check(wsrc.state == "UNKNOWN" and len(wsrc.extra["reconciliation"]) == 3,
      "PA-3 walks that never serve the same units twice are UNKNOWN after three attempts")

# PA-4: the sample rule is stated in the manifest, and is the order stable_sample draws
check(m1["sample_rule"] == snap.SAMPLE_RULE and "random.Random" in m1["sample_rule"] and "Fisher-Yates" in m1["sample_rule"],
      "PA-4 the manifest states the rule verify samples by")
SAMPLE_RULE_8 = (
    "verify sorts each pool (tips: the finding ids of its ok rows; work-units: its slugs), orders it by a Fisher-Yates "
    "shuffle driven only by random.Random(<the manifest's sha256, lowercase hex>).random() (for i from 0 to n-2: j = i "
    "+ int(random() * (n - i)), then items i and j swap), and compares items in that order until 5 comparisons are "
    "made. An item coord no longer serves (a tip superseded, at the end of a supersession chain longer than 10, or not "
    "visible; a unit whose read answers coord's not-found body, or a unit re-created since: its slug names another id, "
    "created after the snapshot's) is a NOTE and the next item takes its place, at most 5 times per pool; past that "
    "the pool is UNREADABLE")
check(snap.SAMPLE_RULE == SAMPLE_RULE_8,
      "R14/T-3 sample_rule is /8's text, which status compares verbatim: it names a tip at the end of a supersession "
      "chain longer than 10 among the items coord no longer serves, as /7's did not, and any other wording is a "
      "schema change")


def rule_order(pool, seed):
    """The sample order as SAMPLE_RULE states it, written from the rule's text."""
    items, rng = sorted(pool), random.Random(seed)
    for i in range(len(items) - 1):
        j = i + int(rng.random() * (len(items) - i))
        items[i], items[j] = items[j], items[i]
    return items


pool = [str(uuid.UUID(int=i)) for i in range(40)]
check(all(rule_order(pool, seed) == snap.stable_sample(sorted(pool), len(pool), seed) for seed in ("a" * 64, manifest_sha)),
      "PA-4 an implementation written from the stated rule draws the order stable_sample draws")
rule_dir = os.path.join(TMP, "rule", "2026-12-07")
rewrite_manifest(s1, rule_dir, lambda m: m.update(sample_rule="random.Random(sha).sample(sorted(pool), 5)"))
rc, _, err = status("new", os.path.join(TMP, "STATUS.rule.md"), rule_dir)
check(rc == 2 and "sample_rule" in err, "PA-4 status refuses a manifest stating another sample rule")

# PA-5: recount ties each entry's state to its rows and counts, and recounts every count its rows determine
intake_rows = [{"repo": "a", "state": "ok", "intake_class": "LAUNCH"}, {"repo": "b", "state": "UNKNOWN"}]
intake_entry = {"rows": 2, "unknown_rows": 1, "state": "partial", "reasons": ["1 of 2 could not be read"],
                "detail_intake_class_unknown_by_reason": {}}
check(snap.recount("intake", intake_entry, intake_rows) == [], "PA-5 control: a partial intake entry matching its rows")

def only(problems, words):
    """The one problem recount found contains `words`, and it found no other."""
    return len(problems) == 1 and words in problems[0]


check(only(snap.recount("intake", {**intake_entry, "state": "ok", "reasons": []}, intake_rows), "at least partial"),
      "PA-5 an entry reading ok with an UNKNOWN row fails")
check(only(snap.recount("intake", {**intake_entry, "unknown_rows": 2}, [intake_rows[1], {**intake_rows[1], "repo": "c"}]),
           "at least UNKNOWN"), "PA-5 an entry reading partial whose every row is UNKNOWN fails")
one_ok = {**intake_entry, "rows": 1, "unknown_rows": 0}
check(only(snap.recount("intake", {**one_ok, "state": "ok"}, intake_rows[:1]), "ok exactly when it records none")
      and only(snap.recount("intake", {**one_ok, "reasons": []}, intake_rows[:1]), "ok exactly when it records none"),
      "PA-5 ok with a reason fails, and so does partial with none")
check(any("none of ok, partial or UNKNOWN" in p
          for p in snap.recount("intake", {**intake_entry, "state": "fine"}, intake_rows)),
      "PA-5 a state that is none of the three fails")
classed = [{"repo": "a", "state": "ok", "intake_class": "UNKNOWN", "intake_class_reason": "read_timeout"}]
check(any("at least partial" in p for p in snap.recount("intake", {"rows": 1, "unknown_rows": 0, "state": "ok",
                                                                   "reasons": [],
                                                                   "detail_intake_class_unknown_by_reason":
                                                                       {"read_timeout": 1}}, classed))
      and any("intake_class_unknown_by_reason" in p
              for p in snap.recount("intake", {**intake_entry, "rows": 1, "unknown_rows": 0}, classed)),
      "PA-5 intake's UNKNOWN classes are recounted, and make it at least partial")
verdict_rows = [{"slug": "a", "state": "ok", "verdicts": [{"v": 1}]}, {"slug": "b", "state": "ok", "verdicts": []}]
verdict_entry = {"rows": 2, "unknown_rows": 0, "state": "ok", "reasons": [], **{f"detail_{k}": v for k, v in
                                                                               snap.verdict_counts(verdict_rows).items()}}
check(snap.recount("verdicts", verdict_entry, verdict_rows) == []
      and any("units_with_verdicts 1 in the file" in p
              for p in snap.recount("verdicts", {**verdict_entry, "detail_units_with_verdicts": 2}, verdict_rows))
      and any("units_read 2 in the file" in p
              for p in snap.recount("verdicts", {**verdict_entry, "detail_units_read": 3}, verdict_rows)),
      "PA-5 verdicts' units_read and units_with_verdicts are recounted")
tip_rows = [{"state": "ok", "finding": {"finding_id": pool[0]}, "requested_id": pool[0], "id_sources": ["head"],
             "followed": [pool[9]], "body_sha256": snap.body_digest({"finding_id": pool[0]})},
            {"state": "UNKNOWN", "cause": "not_visible", "requested_id": pool[1], "id_sources": ["previous_snapshot"],
             "followed": []}]
tip_entry = {"rows": 2, "unknown_rows": 1, "state": "partial", "reasons": ["1 of 2"], "detail_ids_not_uuid": {},
             "detail_union_gaps": [], "detail_chain_gap": None,
             **{f"detail_{k}": v for k, v in snap.tip_counts(tip_rows).items()}}
check(snap.recount("tips", tip_entry, tip_rows) == []
      and all(any(key in p for p in snap.recount("tips", {**tip_entry, f"detail_{key}": wrong}, tip_rows))
              for key, wrong in (("unknown_by_cause", {"unanswered": 1}), ("followed_superseded", 0),
                                 ("ids_by_source", {**tip_entry.get("detail_ids_by_source"), "previous_snapshot": 0})))
      and only(snap.recount("tips", {"rows": 1, "unknown_rows": 0, "state": "ok", "reasons": [],
                                     "detail_ids_not_uuid": {"head": 1}, "detail_union_gaps": [],
                                     **{f"detail_{k}": v for k, v in snap.tip_counts(tip_rows[:1]).items()}},
                            tip_rows[:1]), "at least partial"),
      "PA-5 tips' causes, superseded reads and id sources are recounted; ids that are not uuids make it partial")
# R10-A3: the digest the verify gate compares coord's body with is the digest of the body the row stores
forged_digest = [{**tip_rows[0], "body_sha256": snap.body_digest({"body": "another body"})}, tip_rows[1]]
no_digest = [{k: v for k, v in tip_rows[0].items() if k != "body_sha256"}, tip_rows[1]]
edited_body = [{**tip_rows[0], "finding": {**tip_rows[0]["finding"], "body": "edited after the digest"}}, tip_rows[1]]
check(all(only(snap.recount("tips", tip_entry, rows_d), "1 ok tip rows whose body_sha256 is not the digest of the body "
                                                      f"they store (first: {pool[0]})")
          for rows_d in (forged_digest, no_digest, edited_body))
      and snap.recount("tips", tip_entry, [tip_rows[0], {**tip_rows[1], "body_sha256": "x"}]) == [],
      "R10-A3 recount checks each ok tip row's body_sha256 against the body it stores (a forged digest, none, or a "
      "body edited after it), and only the ok rows")
SOUND = {"window_sound": True, "held_is_list": True}
held_entry = {"rows": 1, "unknown_rows": 0, "state": "ok", "reasons": [],
              "detail_journal": {"held_at_cap": 1, "counts_held_at_cap": 1, **SOUND}}
held_rows = [{"state": "ok", "held_id": pool[0]}]
check(snap.recount("held-rows", held_entry, held_rows) == []
      and any("journal lists 2" in p for p in snap.recount(
          "held-rows", {**held_entry, "detail_journal": {"held_at_cap": 2, "counts_held_at_cap": 2, **SOUND}},
          held_rows))
      and any("at least UNKNOWN" in p for p in snap.recount(
          "held-rows", {**held_entry, "detail_journal": {"held_at_cap": 1, "counts_held_at_cap": 3, **SOUND}},
          held_rows)),
      "PA-5 held-rows' list is checked against the file, and a journal count off its list makes it UNKNOWN")
whole_chains = [{"history_truncated": False}, {"history_truncated": False}]
walked = {"rows": 2, "unknown_rows": 0, "state": "ok", "reasons": [], "detail_history_not_whole": 0,
          "detail_attempts": [{"error": None, "unique": 2, "total_matching": 2, "rows": 2}]}
check(snap.recount("interventions", walked, whole_chains) == []
      and any("at least UNKNOWN" in p for p in snap.recount(
          "interventions", {**walked, "detail_attempts": [{"error": None, "unique": 2, "total_matching": 3, "rows": 2}]},
          whole_chains))
      and any("at least UNKNOWN" in p for p in snap.recount(
          "red-main", {**walked, "detail_attempts": [{"error": "page 2: http 503", "unique": 2, "total_count": 2}]},
          [{}, {}])),
      "PA-5 interventions and red-main read ok only with an attempt that reconciled the file's rows")
check(any("at least UNKNOWN" in p for p in snap.recount("verification-metrics", {"rows": 1, "unknown_rows": 0,
                                                                                 "state": "ok", "reasons": []},
                                                        [{"degraded": True, "reason": "x"}])),
      "PA-5 a document coord answered degraded cannot read ok")
vet_rows = [{**u, snap.PAGE_VET_ERROR: {"error": "vet_state_read_failed"}} for u in units(6)]
check(any("at least partial" in p for p in snap.recount("work-units", {**walked_entry(6),
                                                                       "detail_vet_state_unknown_rows": 6}, vet_rows)),
      "PA-5 a work-units entry reading ok over rows whose vet_state is UNKNOWN fails")
forged_ok = {**entry_of(cite(UnitCoord(card_of=lambda pair: uncorroborated if pair[1] == 0 else None))),
             "state": "ok", "reasons": []}
check(any("at least partial" in p
          for p in snap.recount("citations", forged_ok, cite(UnitCoord(card_of=lambda pair: uncorroborated
                                                                       if pair[1] == 0 else None)).rows)),
      "PA-5 a citations entry reading ok beside an uncorroborated stamp fails")

# T-1: an earlier manifest whose own prev is not its STATUS line's prev, though every hash matches
t1_repo = new_repo("t1-repo")
t1_status = write(os.path.join(TMP, "STATUS.t1.md"), status_text(os.path.join(s1, "manifest.json"),
                                                                  os.path.join(wrong_prev, "manifest.json")))
publish(t1_repo, s1, "2026-12-07", t1_status)
publish(t1_repo, wrong_prev, "2026-12-14", t1_status)
wrong_sha = snap.sha256(open(os.path.join(wrong_prev, "manifest.json"), "rb").read())
third = os.path.join(TMP, "t1", "2026-12-21")
third_manifest = rewrite_manifest(s2, third, lambda m: m.update(prev=wrong_sha, date="2026-12-21"))
check(all(ok for ok, _ in snap.chain_links([m for m in (snap.SNAPSHOT_LINE_RE.match(t)
                                                          for t in open(t1_status).read().splitlines()) if m])),
      "T-1 control: the hand-written STATUS.md's own links hold")
rc, _, err = status(t1_status, os.path.join(TMP, "STATUS.t1.out.md"), third, root=t1_repo)
check(rc == 2 and f"with prev {'d' * 64}" in err and not os.path.exists(os.path.join(TMP, "STATUS.t1.out.md")),
      "T-1 status refuses an earlier manifest whose own prev is not its line's prev")
publish(t1_repo, third, "2026-12-21", write(os.path.join(TMP, "STATUS.t1v.md"),
                                            status_text(os.path.join(s1, "manifest.json"),
                                                        os.path.join(wrong_prev, "manifest.json"), third_manifest)))
rc, lines = verify(world, t1_repo, date="2026-12-21")
check(rc == 1 and any(line.startswith("FAIL snapshot 2026-12-14: manifest.json hashes to") and f"with prev {'d' * 64}" in line
                      for line in lines),
      f"T-1 verify FAILs the same chain (exit {rc})")

# PA-7 end to end: every sampled unit deleted is more NOTEs than one sample replaces: UNREADABLE
world.deleted_after_walk.update(u["slug"] for u in world.units)
rc, lines = verify(world, repo)
world.deleted_after_walk.clear()
check(rc == 2 and sum(line.startswith("NOTE unit ") for line in lines) == 6
      and any(line.startswith("UNREADABLE work-units: 6 sampled items are no longer served") for line in lines),
      f"PA-7 verify stops a pool whose every item is gone, UNREADABLE (exit {rc})")

# ── round 6: A1, A2, A4, A6, A7, R6-1, R6-2, T6-1, T6-2, T6-3 ───────────────

# A2: the S0 denominator is the plan's list of other sources; verification-metrics is core
check(set(snap.OTHER_SOURCES) == {"tips", "interventions", "reverts", "red-main", "intake", "slot-hours", "h-build",
                                  "held-rows", "queue", "edges"}
      and snap.LEGACY_OTHER_SOURCES == snap.OTHER_SOURCES[:8]
      and snap.CORE_ENTRIES == ("work-units", "citations", "verdicts", "verification-metrics")
      and snap.SOURCES == (*snap.CORE_ENTRIES, *snap.OTHER_SOURCES),
      "A2/P3b the other sources are plan Phase 1's list but the core (h-build in, verification-metrics core), and the "
      "queue and edges plan Phase 3b added")
unread_r6 = snap.unread_entry("hand-made")
state_r6, reasons_r6 = state_of(tips=unread_r6, interventions=unread_r6, queue=unread_r6, **{"held-rows": unread_r6})
check(state_r6 == "UNKNOWN" and any("only 4 of 10 other sources" in r for r in reasons_r6),
      "A2 4 of 10 other sources readable (tips, interventions, held-rows, queue, reverts, h-build UNKNOWN) stops by S0")
state_r6, reasons_r6 = state_of(**{"verification-metrics": unread_r6})
check(state_r6 == "UNKNOWN" and any("verification-metrics (state UNKNOWN)" in r for r in reasons_r6),
      "A2 verification-metrics unread is a core source not read whole: UNKNOWN")
hb = m1["files"]["h-build"]
check(hb["path"] is None and hb["state"] == "UNKNOWN" and hb["rows"] is None and hb["reasons"] == [snap.H_BUILD_UNKNOWN]
      and m1["sources_readable"]["others"] == 10 and m1["sources_readable"]["others_readable"] == 8
      and "verification-metrics" in m1["sources_readable"]["core_whole"],
      "A2 take writes an UNKNOWN h-build entry with no file, and counts 10 other sources, 8 readable")

# A1: the union a tips entry records, apart from its state, is what a chain gap starts from
check(m1["files"]["tips"].get("detail_union_gaps") == [] and m1["files"]["tips"].get("detail_chain_gap") is None,
      "A1 a take whose windows and head were read whole records an empty union_gaps and no chain gap")
check(any("evidence.findings list" in g for g in m10["files"]["tips"].get("detail_union_gaps") or []),
      "A1 a missing evidence list is recorded as a union gap")
check(any("carried along the chain may be incomplete" in g for g in m3["files"]["tips"].get("detail_union_gaps") or []),
      "A1 an inherited chain gap is recorded as a union gap too")
reads_failed = os.path.join(TMP, "reads-failed", "2026-12-07")
rewrite_manifest(s1, reads_failed, lambda m: m["files"]["tips"].update(
    state="UNKNOWN", reasons=["6 of 6 tip ids could not be read: rows with state UNKNOWN"]))
prev_rf = snap.load_prev([reads_failed])
check(prev_rf.gap is None and len(prev_rf.ids) == 6,
      f"A1 a carrier UNKNOWN only because its by-id reads failed names every id: no gap, all 6 carried ({prev_rf.gap})")
no_union = os.path.join(TMP, "no-union", "2026-12-07")
rewrite_manifest(s1, no_union, lambda m: m["files"]["tips"].pop("detail_union_gaps"))
gap_nu = snap.load_prev([no_union]).gap
check(gap_nu is not None and gap_nu["since"] == "2026-12-07" and "not a list of reasons" in gap_nu["cause"],
      f"A1 a carrier that records no union gaps is not known whole: a gap starts there ({gap_nu})")

# R6-1: a recorded chain gap is carried whatever the state, and held as a state floor
forged_gap = os.path.join(TMP, "forged-gap", "2026-12-07")
rewrite_manifest(s1, forged_gap, lambda m: m["files"]["tips"].update(
    detail_chain_gap={"since": "2026-11-30", "cause": "hand-made"}))
gap_fg = snap.load_prev([forged_gap]).gap
check(gap_fg == {"since": "2026-11-30", "cause": "hand-made"},
      f"R6-1 a recorded chain gap is carried even under a tips entry reading ok ({gap_fg})")
odd_gap = os.path.join(TMP, "odd-gap", "2026-12-07")
rewrite_manifest(s1, odd_gap, lambda m: m["files"]["tips"].update(detail_chain_gap="since 2026-11-30"))
gap_og = snap.load_prev([odd_gap]).gap
check(gap_og is not None and gap_og["since"] == "2026-12-07" and "not {since, cause}" in gap_og["cause"],
      f"R6-1 a chain gap that does not parse is still a gap, starting at its carrier ({gap_og})")
whole_tip = {"rows": 1, "unknown_rows": 0, "state": "ok", "reasons": [], "detail_ids_not_uuid": {},
             "detail_union_gaps": [], "detail_chain_gap": None,
             **{f"detail_{k}": v for k, v in snap.tip_counts(tip_rows[:1]).items()}}
check(snap.recount("tips", whole_tip, tip_rows[:1]) == []
      and only(snap.recount("tips", {**whole_tip, "detail_chain_gap": {"since": "2026-11-30", "cause": "x"}},
                            tip_rows[:1]), "at least UNKNOWN")
      and only(snap.recount("tips", {**whole_tip, "detail_union_gaps": ["a window at the cap"]}, tip_rows[:1]),
               "at least UNKNOWN")
      and only(snap.recount("tips", {k: v for k, v in whole_tip.items() if k != "detail_union_gaps"}, tip_rows[:1]),
               "at least UNKNOWN"),
      "R6-1/A1 a tips entry reading ok beside a chain gap, a union gap, or no union record fails")

# R6-2: the contract change is a schema bump, and take chains onto this schema only
check(snap.SCHEMA == "horizon-snapshot/11" and snap.UNREDACTED_SCHEMA == "horizon-snapshot/10"
      and snap.EVALS_PREV_SCHEMA == "horizon-snapshot/9"
      and snap.LEGACY_SCHEMA == "horizon-snapshot/8"
      and snap.PREV_SCHEMAS == (snap.SCHEMA, snap.UNREDACTED_SCHEMA, snap.EVALS_PREV_SCHEMA, snap.LEGACY_SCHEMA)
      and snap.JUDGED_SCHEMAS == snap.PREV_SCHEMAS
      and snap.TAKE_PHASES == (1, 4),
      "R6-2/R7/R9/R11/R12/R13 the manifest contract is horizon-snapshot/8. /7 made a card whose pr_state coord does "
      "not document UNKNOWN, took the phase from take's --phase, required state_reasons to be exactly the recomputed "
      "reasons, refused a coord_build read that names no commit sha, and named coord's probe facts in a patch-id "
      "reason. /8 records each coord_build read's HTTP status and /health status and reads a degraded 503 naming a "
      "build as a read, requires the reverts and h-build entries to name no file, retries a tip read whose 200 holds "
      "no findings list and then reads it UNREADABLE, takes --phase 1 or 4 only, keeps each PR card's "
      "gate_side_successor and acting_tenant, states in sample_rule that a tip at the end of a supersession chain "
      "longer than 10 is a NOTE, reads an empty by-id page whose superseded_by is absent or not a finding uuid as "
      "malformed, and gives a journal held id that is not a uuid the cause id_not_uuid. /9 (plan Phase 3b) records the "
      "procedure's evaluator repo, commit and path, and reads the queue and edges sources; take chains onto /8 and "
      "verify judges it. /10 (plan 2026-12-10 Phase 2) walks every page of the queue door by next_cursor and records "
      "pages, walk_complete and selection_digest; take chains onto /9 and /8 and verify judges both")
v3 = os.path.join(TMP, "v3", "2026-12-07")
rewrite_manifest(s1, v3, lambda m: m.update(schema="horizon-snapshot/3"))
try:
    snap.load_prev([v3])
    check(False, "R6-2/R7 take refuses to chain onto a horizon-snapshot/3 manifest")
except ValueError as exc:
    check("horizon-snapshot/3" in str(exc), "R6-2/R7 take refuses to chain onto a horizon-snapshot/3 manifest")
rc, _, err = status("new", os.path.join(TMP, "STATUS.v3.md"), v3)
check(rc == 2 and "'horizon-snapshot/3'" in err, "R6-2/R7 status refuses a horizon-snapshot/3 manifest")

# A7: a no-file entry records null, never a zero; the manifest holds every source and no other
all_unread = {name: snap.unread_entry("hand-made") for name in snap.SOURCES}
results_a7, _ = snap.check_entries(all_unread, lambda p: None)
check(len(results_a7) == len(snap.SOURCES) and all(v == "PASS" for v, _ in results_a7),
      "A7 an UNKNOWN entry with no file and null counts passes")
for label_a7, files_a7, needle_a7 in (
        ("rows 0", {**all_unread, "reverts": {**all_unread["reverts"], "rows": 0}}, "rows is 0"),
        ("unknown_rows 0", {**all_unread, "reverts": {**all_unread["reverts"], "unknown_rows": 0}},
         "unknown_rows is 0"),
        ("a hash", {**all_unread, "reverts": {**all_unread["reverts"], "sha256": "0" * 64}}, "sha256 is"),
        ("an extra source", {**all_unread, "extra": snap.unread_entry("x")}, "does not read"),
        ("a missing source", {k: v for k, v in all_unread.items() if k != "h-build"}, "has no entry for it")):
    results_a7, _ = snap.check_entries(files_a7, lambda p: None)
    check(any(v == "FAIL" and needle_a7 in line for v, line in results_a7), f"A7 check_entries FAILs {label_a7}")

# A4: interventions counts the chains whose history coord cut, and reads partial
class ChainsCoord:
    def get(self, path, params=None, door=None, final=None):
        return 200, {"interventions": [{"intervention_id": 1, "history_truncated": False},
                                       {"intervention_id": 2, "history_truncated": True}],
                     "total_matching": 2, "truncated": False}


isrc = quiet(snap.read_interventions, ChainsCoord())[0]
check(isrc.state == "partial" and isrc.extra.get("history_not_whole") == 1
      and any("did not serve whole" in r for r in isrc.reasons),
      "A4 take counts a chain whose history coord cut, and reads interventions partial")
check(m1["files"]["interventions"]["state"] == "ok" and m1["files"]["interventions"]["detail_history_not_whole"] == 0,
      "A4 chains that each say history_truncated false read ok, with history_not_whole 0")
cut_chains = [{"history_truncated": False}, {"history_truncated": True}]
check(snap.history_not_whole([{"history_truncated": False}, {"history_truncated": True}, {}, "x"]) == 3
      and any("history_not_whole 1 in the file" in p for p in snap.recount("interventions", walked, cut_chains))
      and only(snap.recount("interventions", {**walked, "detail_history_not_whole": 1}, cut_chains),
               "at least partial"),
      "A4 a cut (or unstated) history is recounted, and makes interventions at least partial")

# T6-3: an interventions attempt that served a chain twice does not reconcile
check(only(snap.recount("interventions", {**walked, "detail_attempts": [{"error": None, "unique": 2,
                                                                          "total_matching": 2, "rows": 3}]},
                        whole_chains), "at least UNKNOWN"),
      "T6-3 an attempt serving 3 rows for 2 distinct chains does not reconcile the file's 2")

# T6-2: units_read leaves an UNKNOWN row out
mixed_verdicts = [*verdict_rows, {"slug": "c", "state": "UNKNOWN", "verdicts": [{"v": 2}]}]
check(snap.verdict_counts(mixed_verdicts)["units_read"] == 2
      and snap.verdict_counts(mixed_verdicts)["units_with_verdicts"] == 1,
      "T6-2 units_read and units_with_verdicts leave an UNKNOWN row out")

# T6-1: the walks must also agree with an overview row_count read around them
wsrc = quiet(snap.read_work_units, WalkCoord([5] * 6, [whole, whole] * 3))[0]
whole_digest = snap.slug_digest([{"slug": s} for s in whole])
problems_t61 = [snap.attempt_problem(a, 6, whole_digest) for a in wsrc.extra["reconciliation"]]
check(wsrc.state == "UNKNOWN" and len(problems_t61) == 3
      and all(p and "no overview row_count read around the walks is 6 (5 before, 5 after)" in p for p in problems_t61),
      "T6-1 two walks that agree while every overview read counts another number are UNKNOWN after three attempts")
digest6 = snap.slug_digest(units(6))
side_off = reconciled_attempt(6, digest6, overview_before={"row_count": 5})
check("reconciled_with names overview_before, and that read's row_count is not 6 (5 before, 6 after)"
      in (snap.attempt_problem(side_off, 6, digest6) or "")
      and snap.attempt_problem({**side_off, "reconciled_with": "overview_after"}, 6, digest6) is None,
      "T6-1 an attempt reconciles only with the overview read it names, and that read must count the walked units")

# A6: an authored_at move is coord's only under a later updated_at
verdict_a6, line_a6 = snap.compare_unit(HealedCoord("2026-12-02T00:00:00Z", updated="2026-12-02T00:00:00Z"), "s",
                                        then_unit)
check(verdict_a6 == "FAIL" and "not attributable to the upsert" in line_a6
      and "snapshot's authored_at is wrong" not in line_a6,
      "A6/PA-2 a date replaced by another under an unchanged updated_at FAILs as a move the upsert did not make, "
      "without claiming the snapshot is wrong")
check(snap.compare_unit(HealedCoord("2026-12-02T00:00:00Z", updated="2026-12-01T00:00:00Z"), "s", then_unit)[0]
      == "FAIL", "A6 a move under an earlier updated_at FAILs")
check(snap.compare_unit(HealedCoord("2026-12-01T00:00:00Z", updated="2026-12-02T00:00:00Z"), "s", then_null)[0]
      == "PASS", "A6 a null filled under an unchanged updated_at is still a heal (a backfill need not touch it)")
verdict_u6, line_u6 = snap.compare_unit(HealedCoord("2026-12-02T00:00:00Z", updated=None), "s", then_unit)
check(verdict_u6 == "UNREADABLE" and "cannot be shown" in line_u6,
      "A6 a move whose live updated_at is not a timestamp is UNREADABLE, not a PASS")
check(snap.compare_unit(HealedCoord("2026-12-02T00:00:00Z"), "s", {**then_unit, "updated_at": None})[0] == "FAIL",
      "A6 a move from a snapshot row with no updated_at FAILs: the move cannot be shown to be coord's")

# ── round 7: A1, A2, A3, A5, T7-1, T7-2 ─────────────────────────────────────

# A1: a PR coord counts landed is never "no land" under land_stamp none
DYING = {"land_stamp": "none", "pr_state": "closed", "merged_at": None, "github_observed_state": "closed",
         "confidence": "fresh"}
for label_r7, card_r7, cited_r7, want_r7, needle_r7 in (
        ("closed, no stamp, no citation reading merged", DYING, False, "UNKNOWN", "rebase-ff land"),
        ("closed, no stamp, a citation reading merged (the dying-land shape)", DYING, True, "UNKNOWN", "dying-land"),
        ("closed, no stamp, GitHub observed merged", {**DYING, "github_observed_state": "merged"}, False, "UNKNOWN",
         "observed state is merged"),
        ("open, no stamp, a citation reading merged", {**DYING, "pr_state": "open"}, True, "UNKNOWN", "dying-land"),
        ("terminal with a stamp, a citation reading merged",
         {"land_stamp": "terminal", "pr_state": "merged", "merged_at": AT}, True, "reading", None)):
    got_r7, why_r7 = snap.land_time_state(card_r7, cited_r7)
    check(got_r7 == want_r7 and (why_r7 is None) == (needle_r7 is None)
          and (needle_r7 is None or needle_r7 in str(why_r7)), f"A1 {label_r7}: merged_at_state {got_r7}")
dying_cite = {"repo": "o/r", "pr_number": 7, "merged": True, "closed_unmerged": True}
src_dl = cite(UnitCoord(more_citations=[dying_cite], card_of=lambda pair: DYING if pair[1] == 7 else None))
card_dl = next(c for r in src_dl.rows for c in r.get("citations", []) if c["pr_number"] == 7)["coord_pr"]
check(card_dl["merged_at_state"] == "UNKNOWN" and "dying-land" in card_dl.get("merged_at_state_reason", "")
      and src_dl.extra["pr_cards_land_unknown"] == 1 and src_dl.extra["pr_cards_land_misjudged"] == 0
      and src_dl.extra["pr_cards_copies_differ"] == 0 and src_dl.state == "partial",
      "A1 take: a closed card with no stamp whose citation reads merged is UNKNOWN, counted, and citations partial")
entry_dl = entry_of(src_dl)
check(snap.recount("citations", entry_dl, src_dl.rows) == [],
      "A1 control: the take's own citations entry recounts clean against its rows")
relabelled = copy.deepcopy(src_dl.rows)
for row_rl in relabelled:
    for cit_rl in row_rl.get("citations", []):
        if cit_rl["pr_number"] == 7:
            cit_rl["coord_pr"]["merged_at_state"] = "reading"
            cit_rl["coord_pr"].pop("merged_at_state_reason", None)
counts_rl = snap.citation_counts(relabelled)
check(counts_rl["pr_cards_land_misjudged"] == 1 and counts_rl["pr_cards_land_unknown"] == 0
      and any("pr_cards_land_misjudged 1 in the file" in p for p in snap.recount("citations", entry_dl, relabelled)),
      "A1 status and verify re-derive each card's land state: a card relabelled reading is counted and fails")
owned_up = {**entry_dl, **{f"detail_{k}": v for k, v in counts_rl.items()}}
check(any("at least UNKNOWN" in p for p in snap.recount("citations", owned_up, relabelled)),
      "A1 an entry whose counts own up to a misjudged card is still held at UNKNOWN")
no_reason = copy.deepcopy(src_dl.rows)
for row_nr in no_reason:
    for cit_nr in row_nr.get("citations", []):
        if cit_nr["pr_number"] == 7:
            cit_nr["coord_pr"].pop("merged_at_state_reason", None)
check(snap.citation_counts(no_reason)["pr_cards_land_misjudged"] == 1,
      "A1 an UNKNOWN card that lost its reason is misjudged too")
card_a = {"state": "ok", "land_stamp": "terminal", "pr_state": "merged", "merged_at": AT, "merged_at_state": "reading"}
rows_cd = [{"slug": "a", "state": "ok", "citations": [{"repo": "o/r", "pr_number": 1, "coord_pr": card_a}]},
           {"slug": "b", "state": "ok", "citations": [{"repo": "o/r", "pr_number": 1,
                                                       "coord_pr": {**card_a, "merged_at": "2026-12-02T00:00:00Z"}}]}]
rows_same = [rows_cd[0], {"slug": "b", "state": "ok",
                          "citations": [{"repo": "o/r", "pr_number": 1, "coord_pr": dict(card_a)}]}]
check(snap.citation_counts(rows_cd)["pr_cards_copies_differ"] == 1
      and snap.citation_counts(rows_same)["pr_cards_copies_differ"] == 0
      and any(f == "UNKNOWN" and "copies_differ" in w
              for f, w in snap.state_floors("citations", {"detail_pr_cards_copies_differ": 1}, [])),
      "A1 two differing copies of one PR's card are counted and hold citations at UNKNOWN; identical copies are not")
check(m1["files"]["citations"].get("detail_pr_cards_land_misjudged") == 0
      and m1["files"]["citations"].get("detail_pr_cards_copies_differ") == 0,
      "A1 a take records no misjudged card and no differing copies")

# A2: a probe coord failed open, or marked not usable, is no answer
FAILED_OPEN = ("initial_eval_failed_open: [verify_before_relying] initial evaluation could not be completed (treated "
               "as open); the gate is registered and will be evaluated by the sweep")


class ProbeCoord:
    """A sql_count of `count`; probes in `failing` answer as coord's fail-open arm does."""

    def __init__(self, count, failing=(), warnings=(), absent=False):
        self.count, self.failing, self.warnings, self.absent = count, set(failing), list(warnings), absent

    def tool(self, name, arguments):
        n = arguments["predicate"]["n"]
        if n in self.failing:
            return {"valid": True, "initial_verdict": "open", "initial_verdict_reason": None,
                    "warnings": [FAILED_OPEN]}, None
        answer = {"valid": True, "initial_verdict": "cleared" if n <= self.count else "open",
                  "initial_verdict_reason": None}
        if not self.absent:
            answer["warnings"] = list(self.warnings)
        return answer, None


check(snap.served_held_count(ProbeCoord(21))[0] == 21, "A2 control: a bisection over bare answers finds 21")
count_fo, how_fo, _ = snap.served_held_count(ProbeCoord(21, failing={2}))
check(count_fo is None and "initial_eval_failed_open:" in how_fo,
      f"A2 a probe coord failed open (open, no reason, its warning) stops the count: UNKNOWN, not 1 ({count_fo})")
check(snap.served_held_count(ProbeCoord(21, absent=True))[0] is None,
      "A2 an answer with no warnings list is no answer: a fail-open cannot be ruled out")
check(snap.served_held_count(ProbeCoord(21, warnings=["initial_verdict_indeterminate: [not_usable] x"]))[0] is None
      and snap.served_held_count(ProbeCoord(21, warnings=["an unregistered shape"]))[0] is None,
      "A2 a not_usable warning, or a warning of another shape, is no answer")
check(snap.served_held_count(ProbeCoord(21, warnings=["registered_as_record_not_watch: [check_intent] x"]))[0] == 21,
      "A2 a warning of another prefix and reading leaves the count")

# A3: the journal's window and held[] list are recorded, and held as floors
journal_m1 = m1["files"]["held-rows"].get("detail_journal") or {}
check(journal_m1.get("window_sound") is True and journal_m1.get("held_is_list") is True,
      "A3 a take records a sound journal window and a held[] list")
src_tj = snap.read_held_rows(TwoJournals().coord_class()(None), 2)
check(src_tj.extra["journal"]["window_sound"] is False and src_tj.state == "UNKNOWN",
      "A3 a journal window with a created_at that does not parse is recorded unsound")


class NoHeldList(Universe):
    def get(self, path, params):
        status_, doc = super().get(path, params)
        if path == "/coord/agent-findings" and params.get("topic") == snap.JOURNAL_TOPIC:
            doc = {**doc, "findings": [dict(doc["findings"][0], artifact_refs={"counts": {"held_at_cap": 0}})]}
        return status_, doc


src_nh = snap.read_held_rows(NoHeldList().coord_class()(None), 2)
check(src_nh.extra["journal"]["held_is_list"] is False and src_nh.state == "UNKNOWN",
      "A3 a newest journal row with no held[] list (and a count of 0) is recorded as such, and UNKNOWN")
held_ok = {"rows": 0, "unknown_rows": 0, "state": "ok", "reasons": [],
           "detail_journal": {"counts_held_at_cap": 0, "held_at_cap": 0, "window_sound": True, "held_is_list": True}}
check(snap.recount("held-rows", held_ok, []) == []
      and only(snap.recount("held-rows", {**held_ok, "detail_journal": {**held_ok["detail_journal"],
                                                                        "window_sound": False}}, []),
               "at least UNKNOWN")
      and only(snap.recount("held-rows", {**held_ok, "detail_journal": {**held_ok["detail_journal"],
                                                                        "held_is_list": False}}, []),
               "at least UNKNOWN"),
      "A3 a held-rows entry reading ok beside an unsound window, or no held[] list, fails; the sound one passes")


# A5: the overview's row_count must be a count
class OverviewCoord:
    def __init__(self, value):
        self.value = value

    def get(self, path, params=None, door=None, final=None):
        return 200, {"row_count": self.value}


check(all(snap.read_overview(OverviewCoord(v))[0] == want for v, want in ((True, None), (-3, None), ("7", None),
                                                                          (7, 7), (0, 0))),
      "A5 a row_count of true, -3 or a string is no reading; 7 and 0 are")


# T7-1: every reason read_tips knows the union is not whole is a union gap, and load_prev starts a gap from it
class TipsWorld(Universe):
    def __init__(self, cause):
        super().__init__()
        self.cause = cause

    def get(self, path, params):
        status_, doc = super().get(path, params)
        if path != "/coord/agent-findings" or "finding_id" in params:
            return status_, doc
        if params.get("topic") == snap.TIPS_TOPIC:
            if self.cause == "dossier unreadable":
                return 503, {"error": "down"}
            if self.cause == "dossier at the cap":
                return 200, {**doc, "limit": len(doc["findings"])}
            if self.cause == "no head":
                return 200, {**doc, "findings": [r for r in doc["findings"]
                                                 if not snap.titled(r, snap.TIPS_HEAD_PREFIX)]}
            if self.cause == "unsound heads":
                other = dict(doc["findings"][0], finding_id=str(uuid.UUID(int=905)), created_at="not a time")
                return 200, {**doc, "findings": [*doc["findings"], other]}
        if params.get("resource_keys") == snap.TIPS_RESOURCE_KEY:
            if self.cause == "resource-key unreadable":
                return 503, {"error": "down"}
            if self.cause == "resource-key at the cap":
                return 200, {"limit": 1, "findings": [{"finding_id": sorted(self.tips)[0]}]}
            # the window names every tip, so a take whose dossier window fails still writes a tips file
            return 200, {"limit": 100, "findings": [{"finding_id": fid} for fid in sorted(self.tips)]}
        return status_, doc


for cause_t71, needle_t71 in (("dossier unreadable", "the dossier topic window could not be read"),
                              ("dossier at the cap", "the dossier topic window was not read whole: it filled"),
                              ("no head", "no overlord-tips head in the dossier topic window"),
                              ("unsound heads", "not every one with a created_at that parses"),
                              ("resource-key unreadable", "the resource-key window could not be read"),
                              ("resource-key at the cap", "the resource-key window was not read whole: it filled")):
    out_t71 = os.path.join(TMP, "t71-" + cause_t71.replace(" ", "-"), "2026-12-07")
    _, m_t71, _ = take(TipsWorld(cause_t71), out_t71)
    gaps_t71 = ((m_t71 or {}).get("files", {}).get("tips") or {}).get("detail_union_gaps") or []
    gap_t71 = snap.load_prev([out_t71]).gap if m_t71 else None
    check(any(needle_t71 in g for g in gaps_t71) and gap_t71 is not None and gap_t71["since"] == "2026-12-07"
          and needle_t71 in gap_t71["cause"],
          f"T7-1 {cause_t71}: recorded as a union gap, and the next take's load_prev starts a chain gap from it")


class PagedTips(Universe):
    """The resource-key window is two pages, and the second alone names the last tip."""
    def get(self, path, params):
        status_, doc = super().get(path, params)
        if path != "/coord/agent-findings" or params.get("resource_keys") != snap.TIPS_RESOURCE_KEY:
            return status_, doc
        ids = sorted(self.tips)
        if params.get("cursor") == "p2":
            return 200, {"limit": 100, "findings": [{"finding_id": EXTRA_PAGED}], "truncated": False,
                         "next_cursor": None}
        return 200, {"limit": 100, "findings": [{"finding_id": fid} for fid in ids], "truncated": True,
                     "next_cursor": "p2"}


EXTRA_PAGED = str(uuid.UUID(int=990))
world_pt = PagedTips()
world_pt.extra[EXTRA_PAGED] = {**next(iter(world_pt.tips.values())), "finding_id": EXTRA_PAGED}
out_pt = os.path.join(TMP, "paged-tips", "2026-12-07")
_, m_pt, _ = take(world_pt, out_pt)
tips_pt = ((m_pt or {}).get("files", {}).get("tips") or {})
check(tips_pt.get("detail_union_gaps") == [] and EXTRA_PAGED in snap.load_prev([out_pt]).ids
      and snap.load_prev([out_pt]).gap is None,
      "W11 take: a tip only the second page of the resource-key window names is read and carried, with no gap")


# T7-2: a take whose interventions pages serve one chain twice never reconciles
class TwiceCoord:
    def get(self, path, params=None, door=None, final=None):
        return 200, {"interventions": [{"intervention_id": 1, "history_truncated": False},
                                       {"intervention_id": 1, "history_truncated": False}],
                     "total_matching": 1, "truncated": False}


isrc_t72 = quiet(snap.read_interventions, TwiceCoord())[0]
check(isrc_t72.state == "UNKNOWN" and len(isrc_t72.extra["attempts"]) == 3,
      "T7-2 take: interventions pages serving one chain twice never reconcile, and the source is UNKNOWN")

# ── round 8: R8-1 ───────────────────────────────────────────────────────────

# R8-1: a STATUS.md another phase created keeps its title and every line, and gains the description once
about_r8 = [snap.STATUS_ABOUT_OPEN, *snap.text_lines(snap.STATUS_ABOUT), snap.STATUS_ABOUT_CLOSE]
PHASE2_LINES = ["# Horizon programme status", "", "registration: definitions 523b commit=493c"]
got_r8 = snap.with_status_header(PHASE2_LINES)
check(got_r8 == ["# Horizon programme status", "", *about_r8, "", "registration: definitions 523b commit=493c"]
      and snap.with_status_header(got_r8) == got_r8,
      "R8-1 a titled STATUS.md another phase created keeps its title and lines, gains the description once, "
      "and a second pass changes nothing")
check(snap.with_status_header(["# T", "x"]) == ["# T", "", *about_r8, "", "x"],
      "R8-1 a title with no blank line after it gets one before the description")
bare_r8 = ["registration: definitions 1 commit=2"]
own_r8 = snap.text_lines(snap.STATUS_HEADER)
check(snap.with_status_header(bare_r8) == own_r8 + bare_r8 and snap.with_status_header(own_r8) == own_r8
      and own_r8[0] == snap.STATUS_TITLE,
      "R8-1 a file with no title gets the whole header above its lines; the ledger's own header is kept as is")
p2_in = write(os.path.join(TMP, "STATUS.p2.md"), "# Horizon programme status\n\nregistration: definitions x commit=abc\n")
rc, _, err = status(p2_in, os.path.join(TMP, "STATUS.p2.out.md"), s1)
p2_out = (open(os.path.join(TMP, "STATUS.p2.out.md"), encoding="utf-8", newline="").read().split("\n")
          if rc == 0 else [])
p2_snap = next((i for i, line in enumerate(p2_out) if line.startswith("snapshot: ")), -1)
check(rc == 0 and p2_out[:2] == ["# Horizon programme status", ""]
      and [line for line in p2_out if line.startswith("# ")] == ["# Horizon programme status"]
      and "registration: definitions x commit=abc" in p2_out
      and 0 <= p2_out.index("registration: definitions x commit=abc") < p2_snap
      and p2_out[p2_snap + 1].startswith("chain: 1 snapshots, verified "),
      f"R8-1 status on Phase 2's STATUS.md keeps its title and line, then the snapshot and chain lines ({err.strip()[:120]})")

# R8-2: a new chain keeps every line but the earlier chain's
OLD_CHAIN = ["snapshot: 2026-11-30 manifest=" + "a" * 64 + " prev=none rows=5",
             "chain: 1 snapshots, verified 2026-11-30T00:00:00Z"]
nc_in = write(os.path.join(TMP, "STATUS.nc.md"), "\n".join(
    ["# Horizon programme status", "", "registration: definitions x commit=abc", OLD_CHAIN[0], "a6: between",
     OLD_CHAIN[1], "a5: kept"]) + "\n")
rc, _, err = status(nc_in, os.path.join(TMP, "STATUS.nc.out.md"), s1, new_chain=True, replaces="a" * 64)
nc_out = (open(os.path.join(TMP, "STATUS.nc.out.md"), encoding="utf-8", newline="").read().split("\n")
          if rc == 0 else [])
nc_snaps = [line for line in nc_out if line.startswith("snapshot: ")]
check(rc == 0 and "registration: definitions x commit=abc" in nc_out and "a5: kept" in nc_out and "a6: between" in nc_out
      and nc_out[0] == "# Horizon programme status" and not any(line in nc_out for line in OLD_CHAIN)
      and len(nc_snaps) == 1 and nc_snaps[0].startswith("snapshot: 2026-12-07 ") and " prev=none " in nc_snaps[0]
      and [line[:len("chain: 1 snapshots, verified ")] for line in nc_out if line.startswith("chain: ")]
      == ["chain: 1 snapshots, verified "],
      f"R8-2 status --new-chain drops the earlier chain's snapshot and chain lines and keeps every other ({err.strip()[:100]})")
rc, _, err = status(nc_in, os.path.join(TMP, "STATUS.nc2.out.md"), s1, replaces="a" * 64)
check(rc == 2 and "give --new-chain" in err,
      "R8-2 a snapshot that starts a chain, onto a STATUS.md holding one, is refused naming --new-chain")
same_day = write(os.path.join(TMP, "STATUS.nc3.md"), "\n".join(
    ["registration: x", "snapshot: 2026-12-07 manifest=" + "b" * 64 + " prev=none rows=5",
     "chain: 1 snapshots, verified 2026-12-07T00:00:00Z"]) + "\n")
rc, _, err = status(same_day, os.path.join(TMP, "STATUS.nc3.out.md"), s1, new_chain=True, replaces="b" * 64)
check(rc == 2 and "dated later than the last of the chain it replaces (2026-12-07)" in err,
      "R8-2 a new chain dated no later than the chain it replaces is refused")
chained_nc = os.path.join(TMP, "nc-chained", "2026-12-07")
rewrite_manifest(s1, chained_nc, lambda m: m.update(prev="c" * 64))
rc, _, err = status(nc_in, os.path.join(TMP, "STATUS.nc4.out.md"), chained_nc, new_chain=True, replaces="a" * 64)
check(rc == 2 and "only a snapshot taken with --first starts one" in err,
      "R8-2 --new-chain refuses a snapshot that chains onto another")
# R25/PA1: --new-chain names the chain it replaces, as STATUS.md held it at the commit the run read. A rerun of status
# on a copy read at a fresh commit (exit 7) gives the same --replaces, so a peer's snapshot published in between is
# refused as a peer's, rather than dropped with the chain; another phase's line alone changes nothing.
peer_in = write(os.path.join(TMP, "STATUS.nc5.md"), "\n".join(
    ["# Horizon programme status", "", "registration: definitions x commit=abc", OLD_CHAIN[0],
     "snapshot: 2026-12-01 manifest=" + "d" * 64 + " prev=" + "a" * 64 + " rows=5", "chain: 2 snapshots, verified "
     "2026-12-01T00:00:00Z", "a5: kept"]) + "\n")
phase_in = write(os.path.join(TMP, "STATUS.nc6.md"), open(nc_in, encoding="utf-8").read() + "a7: another phase\n")
blank_in = write(os.path.join(TMP, "STATUS.nc7.md"), "# Horizon programme status\n\nregistration: x\n")
replace_arms = {
    "no --replaces": status(nc_in, os.path.join(TMP, "STATUS.r1.out.md"), s1, new_chain=True, replaces=None),
    "a peer's snapshot after R": status(peer_in, os.path.join(TMP, "STATUS.r2.out.md"), s1, new_chain=True,
                                        replaces="a" * 64),
    "none, onto a chain": status(nc_in, os.path.join(TMP, "STATUS.r3.out.md"), s1, new_chain=True, replaces="none"),
    "another phase's line after R": status(phase_in, os.path.join(TMP, "STATUS.r4.out.md"), s1, new_chain=True,
                                           replaces="a" * 64),
    "none, onto no chain": status(blank_in, os.path.join(TMP, "STATUS.r5.out.md"), s1, new_chain=True,
                                  replaces="none"),
}
replace_wants = {"no --replaces": (2, "give --replaces"),
                 "a peer's snapshot after R": (2, f"--replaces {'a' * 64} is not the last STATUS snapshot {'d' * 64}: "
                                                  "a peer published a snapshot"),
                 "none, onto a chain": (2, f"--replaces none is not the last STATUS snapshot {'a' * 64}"),
                 "another phase's line after R": (0, ""), "none, onto no chain": (0, "")}
replace_off = [f"{arm}: exit {replace_arms[arm][0]}, {replace_arms[arm][2].strip()[:160]}"
               for arm, (rc_want, text) in replace_wants.items()
               if replace_arms[arm][0] != rc_want or text not in replace_arms[arm][2]]
if "a7: another phase" not in open(os.path.join(TMP, "STATUS.r4.out.md"), encoding="utf-8").read().split("\n"):
    replace_off.append("the rerun after another phase's line dropped it")
try:
    snap.replaces_arg("A" * 64)
    replace_off.append("--replaces takes an uppercase sha")
except argparse.ArgumentTypeError:
    pass
# R26/A1: every snapshot that starts a chain (a first snapshot too, not only a new chain's) names with --replaces the
# newest snapshot of the STATUS.md read at the week's first commit, and status checks it before anything else; a chained
# snapshot gives neither --replaces nor --new-chain. A first snapshot's rerun onto a copy where a peer published a first
# snapshot, or a new chain's rerun where a peer published a new chain, is refused as a peer's snapshot.
PEER_FIRST = "snapshot: 2026-12-01 manifest=" + "e" * 64 + " prev=none rows=5"
peer_first_in = write(os.path.join(TMP, "STATUS.r6.md"), "\n".join(
    ["# Horizon programme status", "", "registration: x", PEER_FIRST, "chain: 1 snapshots, verified 2026-12-01T00:00:00Z"])
    + "\n")
peer_new_in = write(os.path.join(TMP, "STATUS.r7.md"), "\n".join(
    ["# Horizon programme status", "", "registration: x", "snapshot: 2026-12-02 manifest=" + "f" * 64 + " prev=none rows=5",
     "chain: 1 snapshots, verified 2026-12-02T00:00:00Z"]) + "\n")
first_arms = {
    "a first snapshot without --replaces": (status(blank_in, os.path.join(TMP, "STATUS.r8.out.md"), s1, replaces=None),
                                            2, "give --replaces"),
    "a first snapshot's rerun after a peer's first snapshot": (
        status(peer_first_in, os.path.join(TMP, "STATUS.r9.out.md"), s1, replaces="none"), 2,
        f"--replaces none is not the last STATUS snapshot {'e' * 64}: a peer published a snapshot"),
    "a first snapshot's rerun, --new-chain given": (
        status(peer_first_in, os.path.join(TMP, "STATUS.r10.out.md"), s1, new_chain=True, replaces="none"), 2,
        f"--replaces none is not the last STATUS snapshot {'e' * 64}"),
    "a new chain's rerun after a peer's new chain": (
        status(peer_new_in, os.path.join(TMP, "STATUS.r11.out.md"), s1, new_chain=True, replaces="a" * 64), 2,
        f"--replaces {'a' * 64} is not the last STATUS snapshot {'f' * 64}: a peer published a snapshot"),
    "the chain read at the first commit, no --new-chain": (
        status(nc_in, os.path.join(TMP, "STATUS.r12.out.md"), s1, replaces="a" * 64), 2,
        f"held one (its newest {'a' * 64}, which --replaces names): give --new-chain"),
    "a chained snapshot given --replaces": (
        status(nc_in, os.path.join(TMP, "STATUS.r13.out.md"), chained_nc, replaces="a" * 64), 2,
        "only a snapshot taken with --first starts one"),
    "a first snapshot onto no chain": (status(blank_in, os.path.join(TMP, "STATUS.r14.out.md"), s1, replaces="none"),
                                       0, ""),
}
first_off = [f"{arm}: exit {res[0]}, {res[2].strip()[:200]}" for arm, (res, rc_want, text) in first_arms.items()
             if res[0] != rc_want or text not in res[2]]
first_off += [f"{arm}: wrote {out}" for arm, out in (("a first snapshot's rerun after a peer's first snapshot",
                                                         "STATUS.r9.out.md"),
                                                        ("a new chain's rerun after a peer's new chain", "STATUS.r11.out.md"))
              if os.path.exists(os.path.join(TMP, out))]
check(first_off == [],
      f"R26/A1 a snapshot that starts a chain needs --replaces, first snapshot or new chain alike, checked before the "
      f"chain it would start; a peer's first snapshot or new chain after the first commit is refused as a peer's, and "
      f"a chained snapshot takes no --replaces ({first_off})")
check(replace_off == [],
      f"R25/PA1 --new-chain needs --replaces, the newest snapshot of the STATUS.md read at R; a copy whose newest is "
      f"another (a peer's, published after R) is refused as a peer's snapshot, and another phase's line is kept "
      f"({replace_off})")

# ── round 9: PA-1, N-1, N-2, PA-2, T8-1, T8-2, T8-3 ─────────────────────────

# PA-1: a no-land is an observation only as of coord's last look at the PR. R11/A1: a closed PR's no-land is no
# observation at all (coord probes for a content land only on a PR GitHub still reports open), and a PR carrying
# coord's patch-id land evidence may have landed, whatever any citation of it reads.
VERIFIED = "2026-12-01T00:00:00Z"
NONE_R9 = {"land_stamp": "none", "merged_at": None, "pr_state": "open", "github_observed_state": "open"}
CLOSED_R9 = {**NONE_R9, "pr_state": "closed", "github_observed_state": "closed"}
DRAFT_STALE = {**NONE_R9, "pr_state": "draft", "github_observed_state": "draft", "confidence": "stale",
               "last_verified_at": VERIFIED}
CLOSED_NEEDLE = "on a closed PR: coord's own rebase-ff land"
for label_r9, card_r9, merged_r9, want_r9, needle_r9 in (
        ("open, verified within the TTL", {**NONE_R9, "confidence": "fresh"}, False, "reading", None),
        ("open, stale", {**NONE_R9, "confidence": "stale", "last_verified_at": VERIFIED}, False, "stale", VERIFIED),
        ("draft, stale", DRAFT_STALE, False, "stale", "not at the take"),
        ("open, never verified", {**NONE_R9, "confidence": "unknown"}, False, "UNKNOWN", "'unknown'"),
        ("open, no confidence served", dict(NONE_R9), False, "UNKNOWN", "'None'"),
        ("open, a confidence coord does not document", {**NONE_R9, "confidence": "warm"}, False, "UNKNOWN", "'warm'"),
        ("terminal with a stamp, stale", {"land_stamp": "terminal", "pr_state": "merged", "merged_at": AT,
                                          "confidence": "stale"}, False, "reading", None),
        ("terminal_uncorroborated with a stamp, stale", {"land_stamp": "terminal_uncorroborated", "pr_state": "merged",
                                                         "merged_at": AT, "confidence": "stale"}, False,
         "uncorroborated", "withholds confidence"),
        ("closed, verified within the TTL", {**CLOSED_R9, "confidence": "fresh"}, False, "UNKNOWN", CLOSED_NEEDLE),
        ("closed, stale", {**CLOSED_R9, "confidence": "stale", "last_verified_at": VERIFIED}, False, "UNKNOWN",
         CLOSED_NEEDLE),
        ("closed, never verified", {**CLOSED_R9, "confidence": "unknown"}, False, "UNKNOWN", CLOSED_NEEDLE),
        ("closed by GitHub's observed state alone", {**NONE_R9, "github_observed_state": "closed",
                                                     "confidence": "fresh"}, False, "UNKNOWN", CLOSED_NEEDLE),
        ("closed by pr_state alone", {**NONE_R9, "pr_state": "closed", "confidence": "fresh"}, False, "UNKNOWN",
         CLOSED_NEEDLE),
        ("closed, a citation reading merged (the dying-land shape)", {**CLOSED_R9, "confidence": "fresh"}, True,
         "UNKNOWN", "dying-land"),
        ("open, patch-id evidence reading landed", {**NONE_R9, "confidence": "fresh",
                                                    "landed_by_patch_id": {"verdict": "landed"}}, False, "UNKNOWN",
         "so by patch-id history the PR landed, a claim coord's land readers admit only when base_on_github reads "
         "reachable; recorded twins_probe absent, revert_probe absent, base_on_github absent, content absent"),
        ("open, patch-id evidence reading landed on a base GitHub's main holds",
         {**NONE_R9, "confidence": "fresh", "landed_by_patch_id": {"verdict": "landed", "twins_probe": "found",
                                                                   "revert_probe": "none", "content": "identical",
                                                                   "base_on_github": "reachable"}},
         False, "UNKNOWN", "recorded twins_probe found, revert_probe none, base_on_github reachable, content identical"),
        ("open, patch-id evidence reading unknown, its probe facts named",
         {**NONE_R9, "confidence": "fresh", "landed_by_patch_id": {"verdict": "unknown", "twins_probe": "declined",
                                                                   "revert_probe": "not_run", "content": "identical"}},
         False, "UNKNOWN", "coord did not establish a land: with no revert located, unknown is its verdict when the "
                           "revert probe did not run to a clear answer, the base could not be placed on GitHub's main, "
                           "or the twins do not cover every dropped commit, so the PR may have landed; recorded "
                           "twins_probe declined, revert_probe not_run, base_on_github absent, content identical"),
        ("draft, stale, patch-id evidence reading reverted_upstream",
         {**DRAFT_STALE, "landed_by_patch_id": {"verdict": "reverted_upstream"}}, False, "UNKNOWN",
         "has since reverted one of them"),
        ("open, patch-id evidence reading unknown", {**NONE_R9, "confidence": "fresh",
                                                     "landed_by_patch_id": {"verdict": "unknown"}}, False, "UNKNOWN",
         "so the PR may have landed"),
        ("open, patch-id evidence whose verdict coord does not document",
         {**NONE_R9, "confidence": "fresh", "landed_by_patch_id": {"verdict": "maybe"}}, False, "UNKNOWN",
         "'maybe': a verdict coord does not document"),
        ("open, patch-id evidence that is not an object", {**NONE_R9, "confidence": "fresh",
                                                           "landed_by_patch_id": "landed"}, False, "UNKNOWN",
         "'None': a verdict coord does not document"),
        ("closed, patch-id evidence reading landed", {**CLOSED_R9, "confidence": "fresh",
                                                      "landed_by_patch_id": {"verdict": "landed"}}, False, "UNKNOWN",
         "so by patch-id history the PR landed"),
        ("draft, verified within the TTL", {**NONE_R9, "pr_state": "draft", "github_observed_state": "draft",
                                            "confidence": "fresh"}, False, "reading", None),
        ("no pr_state served, verified within the TTL", {**{k: v for k, v in NONE_R9.items() if k != "pr_state"},
                                                         "confidence": "fresh"}, False, "UNKNOWN",
         "pr_state is 'None', not a state coord documents"),
        ("a pr_state coord does not document, stale", {**NONE_R9, "pr_state": "queued", "confidence": "stale",
                                                       "last_verified_at": VERIFIED}, False, "UNKNOWN",
         "pr_state is 'queued', not a state coord documents"),
        ("pr_state open with GitHub reporting it merged", {**NONE_R9, "github_observed_state": "merged",
                                                           "confidence": "fresh"}, False, "UNKNOWN",
         "GitHub's observed state is merged: the PR landed"),
        ("open, patch-id evidence null (none recorded)", {**NONE_R9, "confidence": "fresh",
                                                          "landed_by_patch_id": None}, False, "reading", None)):
    got_r9, why_r9 = snap.land_time_state(card_r9, merged_r9)
    check(got_r9 == want_r9 and (why_r9 is None) == (needle_r9 is None)
          and (needle_r9 is None or needle_r9 in str(why_r9)), f"PA-1/A1 {label_r9}: merged_at_state {got_r9} ({why_r9})")


def guarded(label, fn, *args):
    """Call fn, turning an exception into a named FAIL: a defect the check below exists for must fail it by name,
    not by a crash that stops the suite before any check reports."""
    try:
        return fn(*args)
    except Exception as exc:
        check(False, f"{label} raised {type(exc).__name__}: {exc}")
        return None


def r9_cit(number, **over):
    return {"repo": "o/r", "pr_number": number, "closed_unmerged": False, **over}


rows_cl = [{"state": "ok", "delivery": {"evidence_gaps": []},
            "citations": [r9_cit(1, merged=True), r9_cit(2, merged=None), r9_cit(3, merged=False), r9_cit(4),
                          r9_cit(8, merged="true"), r9_cit(9, merged=1),
                          r9_cit(10, merged=False, closed_unmerged=True)]},
           {"state": "ok", "merged_degraded_reason": {"column": "merge_commit_sha"}, "delivery": {"evidence_gaps": []},
            "citations": [r9_cit(5, merged=False), r9_cit(6, merged=True)]},
           {"state": "UNKNOWN", "citations": [r9_cit(7, merged=True)]},
           {"state": "ok", "citations": [{"repo": "o/b", "pr_number": None, "merged": True}]}]
check(guarded("R11 cited_land", snap.cited_land, rows_cl) == {("o/r", 1), ("o/r", 6)},
      "N-1/T9-3 cited_land: a true is merged, even under a degraded predicate; a null, a missing merged, a false, a "
      "closed-never-merged false, the string 'true' and 1 are not; nor is a true in an UNKNOWN row or on a citation "
      "naming no PR")

STALE_OPEN = {**NONE_R9, "confidence": "stale", "last_verified_at": VERIFIED}
src_st = cite(UnitCoord(card_of=lambda pair: STALE_OPEN if pair[1] in (0, 1) else None), n=6)
card_st = next(c for r in src_st.rows for c in r.get("citations", []) if c["pr_number"] == 0)["coord_pr"]
state_st, _ = state_with(files_with(citations=entry_of(src_st)))
check(card_st["merged_at_state"] == "stale" and VERIFIED in card_st.get("merged_at_state_reason", "")
      and src_st.extra["pr_cards_land_stale"] == 2 and src_st.extra["pr_cards_land_unknown"] == 0
      and src_st.state == "partial" and any("merged_at_state stale" in r for r in src_st.reasons)
      and state_st == "complete" and snap.recount("citations", entry_of(src_st), src_st.rows) == [],
      "PA-1 take: two stale no-land cards of six are labelled stale, counted apart, citations partial, the snapshot "
      "complete, and recount agrees")
src_st3 = cite(UnitCoord(card_of=lambda pair: STALE_OPEN if pair[1] in (0, 1) else None), n=3)
check(src_st3.state == "UNKNOWN" and any("2 with merged_at_state stale" in r for r in src_st3.reasons),
      "PA-1 two stale no-land cards of three cited PRs is more than half with no land time as of the take: UNKNOWN")
relabel_st = copy.deepcopy(src_st.rows)
for row_x in relabel_st:
    for cit_x in row_x.get("citations", []):
        if cit_x["pr_number"] == 0:
            cit_x["coord_pr"]["merged_at_state"] = "reading"
            cit_x["coord_pr"].pop("merged_at_state_reason", None)
check(snap.citation_counts(relabel_st)["pr_cards_land_misjudged"] == 1
      and any("pr_cards_land_stale 1 in the file" in p for p in snap.recount("citations", entry_of(src_st), relabel_st)),
      "PA-1 status and verify re-derive a stale card: one relabelled reading is misjudged, and its count disagrees")
no_stale_count = dict(files_with()["citations"])
del no_stale_count["detail_pr_cards_land_stale"]
check(snap.card_rule(no_stale_count) == "the entry records no PR-card counts"
      and ("partial", "detail_pr_cards_land_stale 3")
      in snap.state_floors("citations", {"detail_pr_cards_land_stale": 3}, []),
      "PA-1 an entry that does not count its stale cards is not whole, and a stale count floors citations at partial")

CLOSED_FRESH = {**CLOSED_R9, "confidence": "fresh"}
OPEN_FRESH = {**NONE_R9, "confidence": "fresh"}
CLOSED_STALE = {**CLOSED_R9, "confidence": "stale", "last_verified_at": VERIFIED}


def a1_cards(pair):
    return {7: CLOSED_FRESH, 5: OPEN_FRESH, 3: CLOSED_STALE, 2: CLOSED_FRESH, 1: OPEN_FRESH,
            4: {**OPEN_FRESH, "landed_by_patch_id": {"verdict": "landed"}}}.get(pair[1])


# T9-1: the citations as coord sends them. A closed PR's citation reads closed_unmerged true with no gap naming it,
# as coord answers for a shipped unit (it folds its unprobed content-land gap into an unshipped unit's answer only)
# and as every answer of the 2026-12-08 take read; pr 2's citation row has not seen the close (closed_unmerged
# false); and pr 1 is open again while its citation still reads the close.
src_a1 = cite(UnitCoord(cit_over={"u7": {"closed_unmerged": True}, "u3": {"closed_unmerged": True},
                                  "u1": {"closed_unmerged": True}}, card_of=a1_cards), n=8)
cards_a1 = {c["pr_number"]: c["coord_pr"] for r in src_a1.rows for c in r.get("citations", [])}
check(all(cards_a1[n]["merged_at_state"] == "UNKNOWN" and CLOSED_NEEDLE in cards_a1[n].get("merged_at_state_reason", "")
          for n in (7, 3, 2))
      and cards_a1[4]["merged_at_state"] == "UNKNOWN"
      and "by patch-id history the PR landed" in cards_a1[4]["merged_at_state_reason"]
      and all(cards_a1[n]["merged_at_state"] == "reading" and "merged_at_state_reason" not in cards_a1[n]
              for n in (5, 1))
      and src_a1.extra["pr_cards_land_unknown"] == 4 and src_a1.extra["pr_cards_land_stale"] == 0
      and src_a1.extra["pr_cards_land_misjudged"] == 0 and src_a1.state == "partial"
      and snap.recount("citations", entry_of(src_a1), src_a1.rows) == [],
      "R11/A1/T9-1 take: a closed no-stamp card whose citation reads merged false and closed_unmerged true with no "
      "gap is UNKNOWN, fresh or stale, and so is one whose citation row has not seen the close; an open card carrying "
      "patch-id evidence is UNKNOWN; an open card stays a reading, even one whose citation still reads a close; four "
      "of eight is at most half, so citations is partial; and recount agrees")
relabel_a1 = copy.deepcopy(src_a1.rows)
for row_x in relabel_a1:
    for cit_x in row_x.get("citations", []):
        if cit_x["pr_number"] == 7:
            cit_x["coord_pr"]["merged_at_state"] = "reading"
            cit_x["coord_pr"].pop("merged_at_state_reason", None)
check(snap.citation_counts(relabel_a1)["pr_cards_land_misjudged"] == 1
      and any("pr_cards_land_unknown 3 in the file" in p
              for p in snap.recount("citations", entry_of(src_a1), relabel_a1)),
      "R11/A1 status and verify re-derive a closed no-stamp card: one relabelled reading is misjudged, and its count "
      "disagrees")
src_ol = cite(UnitCoord(cit_over={"u2": {"merged": True}}, card_of=lambda pair: OPEN_FRESH), n=4)
cards_ol = {c["pr_number"]: c["coord_pr"] for r in src_ol.rows for c in r.get("citations", [])}
check(cards_ol[2]["merged_at_state"] == "UNKNOWN" and "dying-land" in cards_ol[2].get("merged_at_state_reason", "")
      and sorted(cards_ol) == [0, 1, 2, 3] and all(cards_ol[n]["merged_at_state"] == "reading" for n in (0, 1, 3))
      and src_ol.extra["pr_cards_land_unknown"] == 1 and src_ol.extra["pr_cards_land_misjudged"] == 0
      and snap.recount("citations", entry_of(src_ol), src_ol.rows) == [],
      "R11/A1 an open card a citation reads merged: true is UNKNOWN on the citation's account, and status and verify "
      "re-derive it from that citation: the recount agrees")
# T10-1: a closed no-stamp PR beside a successor coord records as landed. coord's own answer to that shape is the
# successor's land, never this PR's (tools.rs SupersededBy: "a declaration is INTENT, not content proof"), and the
# snapshot keeps the card's superseded_by as served: the closed PR's no-land stays UNKNOWN, fresh or stale, closed by
# pr_state or by GitHub's observed state alone, beside a successor the same unit cites merged: true.
SUCCESSOR_T10 = {"successor": "o/r#50", "successor_repo": "o/r", "successor_pr": 50, "declared_in": "title",
                 "declared_at": "2026-11-30T00:00:00Z", "successor_state": "merged", "successor_read": "ok",
                 "successor_land_stamp": "terminal",
                 "successor_land": {"merge_commit": "e" * 40, "merged_at": "2026-12-01T00:00:00Z", "land_citation": None},
                 "content": {"tree": "conflict", "paths": 3, "identical": 1, "differing": ["a.py", "b.py"]}}
SUPERSEDED_T10 = {"superseded_by": [SUCCESSOR_T10], "superseded_by_status": "recorded"}
LANDED_T10 = {"pr_state": "merged", "github_observed_state": "merged", "merged_at": "2026-12-01T00:00:00Z",
              "land_stamp": "terminal", "confidence": "fresh"}
for label_t10, card_t10 in (
        ("closed, verified within the TTL", {**CLOSED_R9, **SUPERSEDED_T10, "confidence": "fresh"}),
        ("closed, stale", {**CLOSED_R9, **SUPERSEDED_T10, "confidence": "stale", "last_verified_at": VERIFIED}),
        ("closed by GitHub's observed state alone, verified within the TTL",
         {**NONE_R9, **SUPERSEDED_T10, "github_observed_state": "closed", "confidence": "fresh"}),
        ("closed by GitHub's observed state alone, stale",
         {**NONE_R9, **SUPERSEDED_T10, "github_observed_state": "closed", "confidence": "stale",
          "last_verified_at": VERIFIED})):
    src_t10 = cite(UnitCoord(cit_over={"u0": {"merged": False, "closed_unmerged": True}},
                             more_citations=[{"repo": "o/r", "pr_number": 50, "merged": True, "closed_unmerged": False}],
                             card_of=lambda pair, c=card_t10: c if pair[1] == 0 else LANDED_T10 if pair[1] == 50
                             else OPEN_FRESH), n=4)
    cards_t10 = {c["pr_number"]: c["coord_pr"] for r in src_t10.rows for c in r.get("citations", [])}
    got_t10 = guarded(f"T10-1 land_time_state ({label_t10})", snap.land_time_state, card_t10, False)
    check(got_t10 is not None and got_t10[0] == "UNKNOWN" and CLOSED_NEEDLE in str(got_t10[1])
          and sorted(cards_t10) == [0, 1, 2, 3, 50]
          and cards_t10[0]["merged_at_state"] == "UNKNOWN"
          and CLOSED_NEEDLE in cards_t10[0].get("merged_at_state_reason", "")
          and cards_t10[0].get("superseded_by") == [SUCCESSOR_T10]
          and all(cards_t10[n]["merged_at_state"] == "reading" for n in (1, 2, 3, 50))
          and src_t10.extra["pr_cards_land_unknown"] == 1 and src_t10.extra["pr_cards_land_misjudged"] == 0
          and snap.recount("citations", entry_of(src_t10), src_t10.rows) == [],
          f"T10-1 a closed no-stamp card ({label_t10}) whose declared successor coord records landed, and which the same "
          f"unit cites merged: true, is UNKNOWN on its own closed state; the successor's land is the successor's, and "
          f"recount agrees ({got_t10})")
src_dg = cite(UnitCoord(degraded={"u7"}, card_of=lambda pair: OPEN_FRESH if pair[1] == 7 else None), n=8)
card_dg = next(c for r in src_dg.rows for c in r.get("citations", []) if c["pr_number"] == 7)["coord_pr"]
check(card_dg["merged_at_state"] == "reading" and src_dg.extra["units_merged_degraded"] == 1
      and src_dg.state == "partial" and any("merged_degraded_reason" in r for r in src_dg.reasons)
      and snap.recount("citations", entry_of(src_dg), src_dg.rows) == [],
      "N-1 take: an answer carrying merged_degraded_reason is counted and makes citations partial, and an open card it "
      "cites keeps the reading its own fields give")


def stale_gap(repo, pr):
    """coord's stale_row_gap() string (delivery_view.rs), as its format! renders it."""
    return (f"{repo}#{pr} reads unmerged on a STALE cached row that could not be re-read live — cannot tell "
            "\"not landed\" from \"we did not look\". `coord_work_unit_refresh_citations` on this slug is the reader "
            "that resolves it, and it is granted to device principals")


src_gp = cite(UnitCoord(gaps={"u5": [stale_gap("o/r", 5)]}, card_of=a1_cards), n=8)
cards_gp = {c["pr_number"]: c["coord_pr"] for r in src_gp.rows for c in r.get("citations", [])}
check(cards_gp[5]["merged_at_state"] == "reading" and cards_gp[7]["merged_at_state"] == "UNKNOWN",
      "R11 a STALE cached row gap naming an open card's PR leaves the reading the card's own fields give: the card, not "
      "a citations answer's evidence_gaps, says when coord last looked at the PR")

# T9-4: card_rule at exactly half of the cited PRs with no land time
half_rule = {**files_with()["citations"], "detail_distinct_prs": 4, "detail_pr_cards_unknown": 1,
             "detail_pr_cards_land_unknown": 1, "detail_pr_cards_land_stale": 0}
check(snap.card_rule(half_rule) is None
      and "more than half" in str(snap.card_rule({**half_rule, "detail_pr_cards_land_stale": 1})),
      "T9-4 card_rule: exactly half of the cited PRs with no land time is at most half; one more is more")


# T9-5: a pool of exactly SAMPLE_SIZE is enough
def with_pools(tips, slugs):
    files = files_with()
    files["tips"] = {**files["tips"], "detail_sample_pool": tips}
    files["work-units"] = {**files["work-units"], "detail_sample_pool": slugs}
    return files


state_p5, reasons_p5 = state_with(with_pools(5, 5))
state_p4, reasons_p4 = state_with(with_pools(5, 4))
five = snap.compare_sample(["a", "b", "c", "d", "e"], lambda item: ("PASS", f"item {item}"), "units")
check(state_p5 == "complete" and not any("the verify gate samples" in r for r in reasons_p5)
      and state_p4 == "UNKNOWN" and any("holds 5 and 4" in r for r in reasons_p4)
      and [verdict for verdict, _ in five] == ["PASS"] * 5,
      "T9-5 a pool of exactly 5 tips and 5 slugs is enough for the verify gate and is compared whole; 4 slugs is not")


# A2: the coord build, read off /health
class BuildCoord:
    """Serves one /health answer."""

    def __init__(self, answer):
        self.answer = answer

    def get(self, path, params=None, door=None, final=None):
        return self.answer if path == "/health" else (404, {"error": f"unexpected {path}"})


SHA_A, SHA_B = "a" * 40, "b" * 40
b_ok = snap.read_coord_build(BuildCoord((200, {"status": "ok", "build_sha": SHA_A, "built_at": "2026-12-08T08:29:28Z",
                                               "schema_version": 1})))
b_unknown = snap.read_coord_build(BuildCoord((200, {"status": "ok", "build_sha": "unknown"})))
b_down = snap.read_coord_build(BuildCoord((None, "retries exhausted")))
b_503 = snap.read_coord_build(BuildCoord((503, {"status": "degraded", "build_sha": SHA_A})))
b_503_bare = snap.read_coord_build(BuildCoord((503, {"status": "degraded"})))
b_502 = snap.read_coord_build(BuildCoord((502, {"status": "ok", "build_sha": SHA_A})))
check(b_ok.get("build_sha") == SHA_A and "error" not in b_ok and b_ok.get("built_at") == "2026-12-08T08:29:28Z"
      and b_ok.get("schema_version") == 1 and snap.ts_key(b_ok.get("read_at")) is not None
      and b_ok.get("http_status") == 200 and b_ok.get("health") == "ok"
      and "not a commit sha" in b_unknown.get("error", "") and b_down.get("error", "").startswith("http None")
      and b_503.get("build_sha") == SHA_A and "error" not in b_503 and b_503.get("http_status") == 503
      and b_503.get("health") == "degraded"
      and b_503_bare.get("error", "").startswith("http 503") and "not a commit sha" in b_503_bare.get("error", "")
      and b_502.get("error", "").startswith("http 502") and "build_sha" not in b_502,
      "R11/A2/R12-A2 read_coord_build records the build coord's /health names, a degraded 503 naming one included, "
      "with the HTTP status and /health's status, and says why when its sha is not a commit, no answer came, or the "
      "answer is neither a 200 nor a degraded 503")

# R12/A3: an entry for a source no served door lets this procedure read names no file: check_entries FAILs one
# that does, and status refuses the snapshot
gz_unread = gzip.compress(b'{"x": 1}\n', mtime=0)
for unread_name in ("reverts", "h-build"):
    files_unread = json.loads(json.dumps(m1["files"]))
    files_unread[unread_name] = {"path": snap.source_file(unread_name), "state": "ok", "rows": 1, "unknown_rows": 0,
                                 "sha256_gz": snap.sha256(gz_unread), "sha256": snap.sha256(gzip.decompress(gz_unread))}
    results_unread, _ = snap.check_entries(
        files_unread, lambda path, name=unread_name: gz_unread if path.startswith(name) else None)
    check(any(verdict == "FAIL" and text.startswith(f"{unread_name}: the entry names a file, and no served door lets")
              for verdict, text in results_unread),
          f"R12/A3 check_entries FAILs a {unread_name} entry that names a file ({[t for v, t in results_unread if v != 'PASS'][:1]})")
dir_a3 = os.path.join(TMP, "a3-reverts", "2026-12-07")


def reverts_with_file(m):
    m["files"]["reverts"] = {"path": snap.source_file("reverts"), "state": "ok", "rows": 1, "unknown_rows": 0,
                             "sha256_gz": snap.sha256(gz_unread), "sha256": snap.sha256(gzip.decompress(gz_unread))}


rewrite_manifest(s1, dir_a3, reverts_with_file)
write_bytes_a3 = open(os.path.join(dir_a3, snap.source_file("reverts")), "wb")
write_bytes_a3.write(gz_unread)
write_bytes_a3.close()
rc_a3, _, err_a3 = status("new", os.path.join(TMP, "STATUS.a3.md"), dir_a3)
check(rc_a3 == 2 and "reverts: the entry names a file, and no served door lets this procedure read" in err_a3
      and not os.path.exists(os.path.join(TMP, "STATUS.a3.md")),
      f"R12/A3 status refuses a snapshot whose reverts entry names a file ({rc_a3}; {err_a3.strip()[:200]})")


# R12/A4: a by-id finding read whose 200 holds no findings list is malformed: retried by take, UNREADABLE in verify
class AnswerCoord:
    """Serves one answer to every GET."""

    def __init__(self, answer):
        self.answer = answer

    def get(self, path, params=None, door=None, final=None):
        return self.answer


malformed_reads = [snap.read_finding(AnswerCoord(answer), "f-mal") for answer in (
    (200, {"available": True}), (200, {"findings": None}), (200, {"findings": "none"}))]
check(all(r.get("state") == "UNKNOWN" and r.get("cause") == "malformed" and "no findings list" in r.get("reason", "")
          and snap.finding_unanswered(r) for r in malformed_reads),
      f"R12/A4 a 200 with no findings list is a malformed read, which take retries ({malformed_reads[0]})")
verdict_mal, text_mal = snap.compare_tip(AnswerCoord((200, {"findings": None})), "f-mal",
                                         {"finding": {"finding_id": "f-mal"}, "body_sha256": "0" * 64})
verdict_nv, _ = snap.compare_tip(AnswerCoord((200, {"findings": [], "superseded_by": None})), "f-nv",
                                 {"finding": {"finding_id": "f-nv"}, "body_sha256": "0" * 64})
check(verdict_mal == "UNREADABLE" and "no findings list" in text_mal and verdict_nv == "NOTE",
      f"R12/A4 verify reads a tip whose answer holds no findings list UNREADABLE, never a NOTE ({verdict_mal}, "
      f"{verdict_nv}; {text_mal[:120]})")

# R14/P-2: an empty by-id page carries superseded_by, a finding uuid or null (findings.rs superseded_by_for_answer);
# any other shape is a malformed read, retried by take and UNREADABLE in verify, never "not visible"
successor_p2 = str(uuid.UUID(int=0xABCDEF))
off_shapes = {"absent": {"findings": []}, "a number": {"findings": [], "superseded_by": 5},
              "an object": {"findings": [], "superseded_by": {"finding_id": successor_p2}},
              "not a uuid": {"findings": [], "superseded_by": "f-next"},
              "upper case": {"findings": [], "superseded_by": successor_p2.upper()},
              "empty": {"findings": [], "superseded_by": ""},
              "a trailing newline": {"findings": [], "superseded_by": successor_p2 + "\n"}}
off_reads = {label: snap.read_finding(AnswerCoord((200, body)), "f-shape") for label, body in off_shapes.items()}
check(all(r.get("state") == "UNKNOWN" and r.get("cause") == "malformed" and snap.finding_unanswered(r)
          for r in off_reads.values()),
      "R14/P-2 an empty by-id page whose superseded_by is absent, or not a finding uuid or null, is a malformed read, "
      f"which take retries ({ {label: r.get('cause') for label, r in off_reads.items()} })")
verdict_abs, text_abs = snap.compare_tip(AnswerCoord((200, {"findings": []})), "f-abs",
                                         {"finding": {"finding_id": "f-abs"}, "body_sha256": "0" * 64})
check(verdict_abs == "UNREADABLE" and "no superseded_by" in text_abs,
      f"R14/P-2 verify reads a tip whose empty page carries no superseded_by UNREADABLE, never a NOTE ({verdict_abs}; "
      f"{text_abs[:120]})")
# R14/M21: what take must NOT re-read: a finding coord answered for, by an empty page with superseded_by null or by a
# supersession chain longer than 10. A re-read of one costs a REREAD_DELAY wait and a breaker reset, and recovers nothing.
null_read = snap.read_finding(AnswerCoord((200, {"findings": [], "superseded_by": None})), "f-null")
check(null_read.get("cause") == "not_visible" and not snap.finding_unanswered(null_read)
      and not snap.finding_unanswered({"state": "UNKNOWN", "cause": "chain_too_long"}),
      f"R14/M21 take does not re-read a finding coord answered for: not visible, or at the end of a supersession chain "
      f"longer than 10 ({null_read})")


def build_problems_of(label, build):
    """build_problems through guarded(): a defect the check below exists for fails it by name, not by a crash
    (None when it raised, which no check below accepts)."""
    return guarded(f"R11/A2 build_problems ({label})", snap.build_problems, build)


bp_same = build_problems_of("one build", {"before": b_ok, "after": dict(b_ok)})
bp_moved = build_problems_of("two builds", {"before": b_ok, "after": {**b_ok, "build_sha": SHA_B}})
bp_down = build_problems_of("no answer before", {"before": b_down, "after": b_ok})
bp_unknown = build_problems_of("a sha that is not a commit after", {"before": b_ok, "after": b_unknown})
bp_none = build_problems_of("no record", None)
bp_half = build_problems_of("no read after", {"before": b_ok})
bp_forged = build_problems_of("no error, and no commit sha", {"before": {"build_sha": None}, "after": {"build_sha": None}})
check(len(bp_forged or ()) == 2 and all("build_sha 'None' is not a commit sha" in p for p in bp_forged or ()),
      "N10-2 build_problems: a read recording no error and no commit sha names no build (a hand-made manifest)")
check(bp_same == []
      and [p for p in bp_moved or () if "changed during the take: /health named aaaaaaaaaaaa before the reads and "
           "bbbbbbbbbbbb after them, so its rows may come from either build" in p]
      and [p for p in bp_down or () if "could not be read before the take (http None" in p]
      and [p for p in bp_unknown or () if "could not be read after" in p]
      and len(bp_none or ()) == 2 and len(bp_half or ()) == 1,
      "R11/A2/R12-A1 build_problems: one build states nothing; /health naming two builds (the rows may come from "
      "either), a failed read on either side, or no record are each stated")
state_bd, reasons_bd = state_with(files_with(), build={"before": b_ok, "after": {**b_ok, "build_sha": SHA_B}})
check(state_bd == "complete" and any("changed during the take" in r for r in reasons_bd),
      "R11/A2 a build that changed during the take is a state reason and leaves the state as it is")


# A5: a unit re-created under its slug since the snapshot
class OneUnitCoord:
    """Answers the by-slug read with one unit."""

    def __init__(self, unit):
        self.unit = unit

    def get(self, path, params=None, door=None, final=None):
        return 200, {"work_unit": dict(self.unit)}


then_a5 = {"id": "id-old", "slug": "s", "created_at": "2026-12-01T00:00:00Z", "authored_at": None,
           "updated_at": "2026-12-01T00:00:00Z"}
verdicts_a5 = {label: snap.compare_unit(OneUnitCoord({**then_a5, **over}), "s", then_a5)
               for label, over in (("later", {"id": "id-new", "created_at": "2026-12-05T00:00:00Z"}),
                                   ("same", {"id": "id-new"}),
                                   ("earlier", {"id": "id-new", "created_at": "2026-11-01T00:00:00Z"}),
                                   ("unreadable", {"id": "id-new", "created_at": "soon"}),
                                   ("other slug", {"id": "id-new", "slug": "t", "created_at": "2026-12-05T00:00:00Z"}))}
check(verdicts_a5["later"][0] == "NOTE" and "re-created since" in verdicts_a5["later"][1]
      and "id-new" in verdicts_a5["later"][1]
      and all(verdicts_a5[k][0] == "FAIL" for k in ("same", "earlier", "unreadable", "other slug")),
      f"R11/A5 a slug now naming another id created after the snapshot's is re-created since, a NOTE; another id under "
      f"the same, an earlier or an unreadable created_at, or under another slug, FAILs ({verdicts_a5})")

# A6: an entry names its own source's file or none
files_a6 = json.load(open(os.path.join(s1, "manifest.json"), encoding="utf-8"))["files"]
vm_a6 = files_a6["verification-metrics"]
files_a6["slot-hours"] = {**files_a6["slot-hours"], **{k: vm_a6[k] for k in ("path", "sha256", "sha256_gz")}}
results_a6, _ = snap.check_entries(files_a6, lambda p: open(os.path.join(s1, p), "rb").read())
check(any(v == "FAIL" and "slot-hours: path 'verification-metrics.json.gz' is not slot-hours.json.gz" in line
          for v, line in results_a6),
      "R11/A6 an entry naming another source's file FAILs, even with that file's hashes")
mis_a6 = os.path.join(TMP, "mis", "2026-12-07")
rewrite_manifest(s1, mis_a6, lambda m: m["files"]["slot-hours"].update(
    {k: m["files"]["verification-metrics"][k] for k in ("path", "sha256", "sha256_gz")}))
rc, _, err = status("new", os.path.join(TMP, "STATUS.mis.md"), mis_a6)
check(rc == 2 and "is not slot-hours.json.gz" in err and not os.path.exists(os.path.join(TMP, "STATUS.mis.md")),
      f"R11/A6 status refuses a manifest whose slot-hours entry names verification-metrics.json.gz ({err.strip()[-160:]})")
lp_a6 = os.path.join(TMP, "lp", "2026-12-07")
rewrite_manifest(s1, lp_a6, lambda m: m["files"]["tips"].update(path="interventions.jsonl.gz"))
try:
    snap.load_prev([lp_a6])
    raised_lp = ""
except ValueError as exc:
    raised_lp = str(exc)
check("names tips path 'interventions.jsonl.gz', not tips.jsonl.gz" in raised_lp,
      f"R11/A6 load_prev refuses a manifest whose tips entry names another source's file ({raised_lp[:120]})")

# N-2: status finds its description by markers only it writes
block_r9 = [snap.STATUS_ABOUT_OPEN, *snap.text_lines(snap.STATUS_ABOUT), snap.STATUS_ABOUT_CLOSE]
other_desc = ["# Horizon programme status", "", snap.text_lines(snap.STATUS_ABOUT)[0], "Phase 5's own description.",
              "", "a5: kept"]
check(snap.with_status_header(other_desc) == ["# Horizon programme status", "", *block_r9, "", *other_desc[2:]],
      "N-2 another phase's description that opens with the ledger's first line does not stand in for the ledger's own")
stale_block = ["# T", "", snap.STATUS_ABOUT_OPEN, "an older description", "of two lines", snap.STATUS_ABOUT_CLOSE, "",
               "registration: x"]
check(snap.with_status_header(stale_block) == ["# T", "", *block_r9, "", "registration: x"],
      "N-2 an edited description replaces the lines between the markers in place, and only those")
for label_m, lines_m, needle_m in (
        ("an opening marker alone", ["# T", snap.STATUS_ABOUT_OPEN, "x"], "1 opening and 0 closing"),
        ("a closing marker alone", ["# T", snap.STATUS_ABOUT_CLOSE], "0 opening and 1 closing"),
        ("two opening markers", ["# T", snap.STATUS_ABOUT_OPEN, snap.STATUS_ABOUT_OPEN, snap.STATUS_ABOUT_CLOSE],
         "2 opening and 1 closing"),
        ("the closing marker first", ["# T", snap.STATUS_ABOUT_CLOSE, "x", snap.STATUS_ABOUT_OPEN],
         "the closing one first")):
    try:
        snap.with_status_header(lines_m)
        raised_m = ""
    except snap.StatusFileError as exc:
        raised_m = str(exc)
    check(needle_m in raised_m, f"N-2 {label_m} is refused, not guessed ({raised_m[:80]})")
broken_in = write(os.path.join(TMP, "STATUS.n2.md"), "\n".join(["# T", "", snap.STATUS_ABOUT_OPEN, "x"]) + "\n")
rc, _, err = status(broken_in, os.path.join(TMP, "STATUS.n2.out.md"), s1)
check(rc == 2 and "description markers" in err and not os.path.exists(os.path.join(TMP, "STATUS.n2.out.md")),
      "N-2 status refuses a STATUS.md whose description markers it cannot place, and writes nothing")

# T8-1: compare_tip FAILs naming each field that differs, against the id the snapshot recorded
fid_r9, other_r9 = str(uuid.UUID(int=0x9001)), str(uuid.UUID(int=0x9002))
then_r9 = {"finding": {"finding_id": fid_r9, "created_at": "2026-11-20T00:00:00Z"},
           "body_sha256": snap.body_digest({"body": "b"})}


def tip_served(**over):
    return FindingsCoord(lambda f: (200, {"findings": [{"finding_id": f, "created_at": "2026-11-20T00:00:00.000Z",
                                                         "body": "b", **over}]}))


check(snap.compare_tip(tip_served(), fid_r9, then_r9)
      == ("PASS", f"tip {fid_r9}: served by its id; created_at and body sha256 match"),
      "T8-1 control: a tip served as the snapshot recorded it PASSes")
for label_t, coord_t, then_t, needle_t in (
        ("body", tip_served(body="b, edited"), then_r9, ": body sha256 DIFFER"),
        ("created_at", tip_served(created_at="2026-11-20T00:00:01Z"), then_r9, ": created_at DIFFER"),
        ("created_at and body", tip_served(created_at="2026-11-20T00:00:01Z", body="c"), then_r9,
         ": created_at, body sha256 DIFFER")):
    verdict_t, line_t = snap.compare_tip(coord_t, fid_r9, then_t)
    check(verdict_t == "FAIL" and needle_t in line_t, f"T8-1 a tip whose {label_t} differs FAILs, naming it ({line_t})")
wrong_id = FindingsCoord(lambda f: (200, {"findings": [{"finding_id": other_r9, "created_at": "2026-11-20T00:00:00Z",
                                                        "body": "b"}]}))
verdict_w, line_w = snap.compare_tip(wrong_id, fid_r9, then_r9)
check(verdict_w == "UNREADABLE" and "none of them that id" in line_w,
      f"R10-A3 a re-read answered with another id's row is UNREADABLE, never compared ({verdict_w}: {line_w})")


# T8-2: an open WITH a reason is no count, even beside a clean warnings list
class ReasonedOpenCoord(ProbeCoord):
    """coord's flattened Indeterminate without its not_usable warning: open, a reason, and warnings []."""

    def __init__(self, count, reasoned):
        super().__init__(count)
        self.reasoned = set(reasoned)

    def tool(self, name, arguments):
        if arguments["predicate"]["n"] in self.reasoned:
            return {"valid": True, "initial_verdict": "open", "initial_verdict_reason": "sql_count timed out",
                    "warnings": []}, None
        return super().tool(name, arguments)


count_ro, how_ro, _ = snap.served_held_count(ReasonedOpenCoord(21, reasoned={2}))
check(count_ro is None and "open (sql_count timed out), which is not a count" in how_ro,
      f"T8-2 an open with a reason beside a clean warnings list stops the count: UNKNOWN, not 1 ({count_ro})")

# T8-3: a sample short of five comparisons is UNREADABLE
res_short = snap.compare_sample(list("abcdef"), lambda x: ("NOTE", f"{x} gone") if x in "ab" else ("PASS", x), "pool")
check(res_short[-1][0] == "UNREADABLE" and "4 of the 5 sample re-reads" in res_short[-1][1]
      and sum(v == "PASS" for v, _ in res_short) == 4,
      "T8-3 a pool of six with two items no longer served makes four comparisons: the sample is UNREADABLE")

# T4: the docstring's word checks are gone: the reviewer reads its claims against coord's source.

# ── redaction ───────────────────────────────────────────────────────────────

# take replaces each address the personal data scan refuses before a row is serialised; verify compares coord's bodies
# as redacted by the same rules; redact rewrites a snapshot published before take did so; scan reads files about to be
# published. ADDRESS is made up, and is on no reserved domain, so the scanner refuses it.
ADDRESS = "jo.doe" + "@" + "made-up-host.com"
ENCODED = ADDRESS.replace("@", "%40")


def address_world():
    world_r = Universe()
    tip = world_r.tips[str(uuid.UUID(int=2))]
    tip["body"] = f"by\n{ADDRESS}, then {ADDRESS.upper()}; {ALLOWED}; n@example.com"
    tip["title"] = f"see ?to={ENCODED}"
    world_r.tips[str(uuid.UUID(int=3))]["artifact_refs"] = {f"seen by {ADDRESS}": [ADDRESS]}
    world_r.unknown_kinds = [ADDRESS]
    world_r.units[3]["slug"] = f"u3 {ADDRESS}"
    return world_r


def snapshot_bytes(directory):
    """Every file of a snapshot directory, decompressed, by name."""
    out = {}
    for name in sorted(os.listdir(directory)):
        with open(os.path.join(directory, name), "rb") as fh:
            data = fh.read()
        out[name] = gzip.decompress(data) if name.endswith(".gz") else data
    return out


def names_address(data):
    """Whether the bytes hold the address, plain or encoded, or a digest of it."""
    low = data.lower()
    return any(needle.encode() in low for needle in (ADDRESS, ENCODED, snap.sha256(ADDRESS.encode())))


def rules_repo(name, scanner=None):
    """Another qontinui-dev-notes stand-in: with another scanner text when one is given."""
    root = new_repo(name)
    os.makedirs(os.path.join(root, "scripts"))
    text = open(SCANNER, encoding="utf-8").read() if scanner is None else scanner
    write(os.path.join(root, snap.SCANNER_PATH), text)
    write(os.path.join(root, snap.ALLOWLIST_PATH), f"{snap.sha256(ALLOWED.encode())}  # allowed\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "--no-verify", "-m", "the rules")
    return root


def take_under(rules_root, world_r, out, ref="HEAD"):
    snap.Coord = world_r.coord_class()
    try:
        return quiet(snap.cmd_take, take_args(out=out, workers=2, mcp_workers=2, rules_root=rules_root, rules_ref=ref))
    finally:
        snap.Coord = RealCoord


redact_world = address_world()
red_dir = os.path.join(TMP, "redacted", "2026-12-07")
rc, red_m, err = take(redact_world, red_dir)
red_bytes = snapshot_bytes(red_dir)
red_tips = {r["finding"]["finding_id"]: r for r in map(json.loads, red_bytes["tips.jsonl.gz"].decode().splitlines())}
red_tip = red_tips[str(uuid.UUID(int=2))]
check(rc == 0 and red_m["state"] == "complete" and not any(names_address(d) for d in red_bytes.values()),
      f"RD1 no file of a snapshot holds an address coord's rows quote, plain, encoded or as a digest (exit {rc}; "
      f"{[n for n, d in red_bytes.items() if names_address(d)]}; {err.strip()[-200:]})")
check(red_tip["finding"]["body"] == f"by\n[EMAIL-1], then [EMAIL-1]; {ALLOWED}; n@example.com"
      and red_tip["finding"]["title"] == "see ?to=[EMAIL-1]"
      and red_tips[str(uuid.UUID(int=3))]["finding"]["artifact_refs"] == {"seen by [EMAIL-1]": ["[EMAIL-1]"]},
      f"RD1 one address keeps one number, an allowed and a reserved one stay, and names are redacted too "
      f"({red_tip['finding']})")
check(red_tip["body_sha256"] == snap.body_digest(red_tip["finding"]),
      "RD1 a tip's body_sha256 is of the body its row holds, never of the body the address was in")
red_field = red_m["redaction"]
check(red_field["commit"] == RULES_COMMIT and red_field["files"]["tips.jsonl.gz"] == {"changed": 4, "withheld": 0}
      and red_field["files"]["manifest.json"]["changed"] >= 1
      and red_field["files"]["slot-hours.json.gz"] == {"changed": 0, "withheld": 0}
      and snap.redaction_problem(red_m) is None,
      f"RD1 the manifest records the rules' commit and each file's counts ({red_field})")
red_units = red_m["files"]["work-units"]
check("u3 [EMAIL-1]" in [json.loads(x)["slug"] for x in red_bytes["work-units.jsonl.gz"].decode().splitlines()]
      and [[w["slugs_sha256"] == red_units["detail_slugs_sha256"] for w in a["walks"]]
           for a in red_units["detail_reconciliation"]] == [[True, True]],
      f"RD1 a unit whose slug held an address keeps its source reconciled, by the digest of the slugs the file holds "
      f"({red_units['state']}: {red_units['reasons']})")
red_repo = new_repo("redacted-repo")
rc_s, _, err_s = status("new", os.path.join(TMP, "STATUS.red.md"), red_dir)
publish(red_repo, red_dir, "2026-12-07", os.path.join(TMP, "STATUS.red.md"))
rc, lines = verify(redact_world, red_repo)
check(rc_s == 0 and rc == 0 and any("refuses no address" in x for x in lines)
      and any(x.startswith("PASS redaction rules") for x in lines),
      f"RD2 status adds it, and verify compares coord's bodies as redacted by the recorded rules (exits {rc_s}, {rc}; "
      f"{err_s.strip()[:200]}; {[x for x in lines if not x.startswith('PASS')][:3]})")
moved_world = address_world()
for moved_tip in moved_world.tips.values():
    moved_tip["body"] += f" and {ADDRESS} more"
rc, lines = verify(moved_world, red_repo)
check(rc == 1 and any(x.startswith("FAIL tip") and "body sha256" in x for x in lines) and not any(map(
    lambda x: ADDRESS in x.lower(), lines)), f"RD2 a body that changed in coord still FAILs, and no line names an address "
    f"(exit {rc})")

for label_r, change_r, rc_want, needle_r in (
        ("no redaction", lambda m: m.pop("redaction"), 1, "redaction is not an object"),
        ("no files", lambda m: m["redaction"].pop("files"), 1, "does not record its files"),
        ("a file it does not name", lambda m: m["redaction"]["files"].pop("tips.jsonl.gz"), 1, "does not record its files"),
        ("half a repair", lambda m: m["redaction"].update(seed_manifest_sha256="a" * 64), 1, "its procedure"),
        ("another scanner", lambda m: m["redaction"]["scanner"].update(sha256="b" * 64), 1, "FAIL redaction rules"),
        ("a commit the repository lacks", lambda m: m["redaction"].update(commit="c" * 40), 2,
         "UNREADABLE tips: coord's bodies cannot be compared")):
    bad_dir = os.path.join(TMP, "badred-" + label_r.replace(" ", "-"), "2026-12-07")
    bad_path = rewrite_manifest(red_dir, bad_dir, change_r)
    bad_repo = new_repo("badred-repo-" + label_r.replace(" ", "-"))
    publish(bad_repo, bad_dir, "2026-12-07", write(os.path.join(TMP, "STATUS.badred.md"), status_text(bad_path)))
    rc, lines = verify(redact_world, bad_repo)
    rc_s, _, err_s = status("new", os.path.join(TMP, "STATUS.badred.out.md"), bad_dir)
    check(rc == rc_want and any(needle_r in x for x in lines)
          and (rc_s == 2) == (needle_r.startswith(("redaction is", "does not", "its proc"))),
          f"RD3 a redaction field with {label_r} is no PASS (verify {rc}, status {rc_s}; "
          f"{[x for x in lines if not x.startswith('PASS')][:2]})")

unmerged = new_repo("unmerged-rules", rooted=False)
publish(unmerged, red_dir, "2026-12-07", os.path.join(TMP, "STATUS.red.md"))
rc, lines = verify(redact_world, unmerged)
check(rc == 1 and any(x.startswith("FAIL redaction rules") and "not in the history" in x for x in lines),
      f"RD3 rules at a commit the published ref's history does not hold are a FAIL, and are not run (exit {rc})")

for label_r, method in (("the published files could not be scanned", "refused"), ("could not be redacted to compare", "redact")):
    whole = getattr(snap.Rules, method)

    def gone(self, *a):
        raise snap.RulesError("the process ended")

    setattr(snap.Rules, method, gone)
    try:
        rc, lines = verify(redact_world, red_repo)
    finally:
        setattr(snap.Rules, method, whole)
    check(rc == 2 and any(x.startswith("UNREADABLE") and label_r in x for x in lines),
          f"RD3 a scanner that ends during verify makes it UNREADABLE: {label_r} (exit {rc})")

# RD4: rules that cannot be read or applied stop take before any read; ones that fail during it leave no manifest
broken = rules_repo("rules-broken", scanner="import nothing_of_that_name\n")
blind = rules_repo("rules-blind", scanner=open(SCANNER, encoding="utf-8").read()
                   + "\ndef read_blob(tally, cov, data, path, commit, cap):\n    pass\n")
unloaded = os.path.join(TMP, "unloaded", "2026-12-07")
unloaded_path = rewrite_manifest(red_dir, unloaded, lambda m: m["redaction"].update(commit=git(broken, "rev-parse", "HEAD")))
publish(broken, unloaded, "2026-12-07", write(os.path.join(TMP, "STATUS.unloaded.md"), status_text(unloaded_path)))
rc, lines = verify(redact_world, broken)
check(rc == 2 and any(x.startswith("UNREADABLE the rules the snapshot was redacted by cannot be applied") for x in lines)
      and not any(x.startswith("FAIL") for x in lines),
      f"RD3 rules in the published history that cannot be applied make verify UNREADABLE (exit {rc}; "
      f"{[x for x in lines if not x.startswith('PASS')][:3]})")
unheld = address_world()
snap.Coord = unheld.coord_class()
try:
    rc, _, err = quiet(snap.cmd_take, take_args(out=os.path.join(TMP, "unheld", "2026-12-14"), date="2026-12-14",
                                                first=False, prev_root=unmerged))
finally:
    snap.Coord = RealCoord
check(rc == 2 and "is not in the history of" in err and "nothing read" in err and unheld.health_reads == 0
      and not os.path.exists(os.path.join(TMP, "unheld")),
      f"RD4 take stops before any read under rules --prev-ref never held, which verify would refuse (exit {rc}; "
      f"{err.strip()[-160:]})")
for label_r, root_r, ref_r in (("no such ref", RULES_ROOT, "refs/heads/none"), ("no scanner", NO_STATUS_ROOT, "HEAD"),
                               ("one that does not load", broken, "HEAD"), ("one that refuses nothing", blind, "HEAD")):
    unread = address_world()
    out_r = os.path.join(TMP, "norules-" + label_r.replace(" ", "-"), "2026-12-07")
    rc, _, err = take_under(root_r, unread, out_r, ref_r)
    check(rc == 2 and "nothing read" in err and unread.health_reads == 0 and not os.path.exists(out_r),
          f"RD4 take under {label_r} stops before any read (exit {rc}; {err.strip()[-160:]})")
real_refused = snap.Rules.refused
snap.Rules.refused = lambda self, data, path: 1
try:
    out_r = os.path.join(TMP, "refused", "2026-12-07")
    rc, _, err = take_under(RULES_ROOT, address_world(), out_r)
finally:
    snap.Rules.refused = real_refused
check(rc == 2 and os.listdir(out_r) == [] and "no manifest written" in err,
      f"RD4 a file the scan still refuses is not kept, and no manifest is written (exit {rc}; {os.listdir(out_r)})")

# RD5: redact. A snapshot taken before take redacted: the same world, with the redaction and the scan answering nothing
raw_dir = os.path.join(TMP, "raw", "2026-12-07")
real_redact = snap.Rules.redact
snap.Rules.redact = lambda self, values: (values, {"changed": 0, "withheld": 0})
snap.Rules.refused = lambda self, data, path: 0
try:
    rc_raw, _, err_raw = take_under(RULES_ROOT, address_world(), raw_dir)
finally:
    snap.Rules.redact, snap.Rules.refused = real_redact, real_refused
raw_repo = new_repo("raw-repo")
publish(raw_repo, raw_dir, "2026-12-07", write(os.path.join(TMP, "STATUS.raw.md"),
                                               status_text(os.path.join(raw_dir, "manifest.json"))))
rc, lines = verify(address_world(), raw_repo)
check(rc == 1 and any(re.match(r"FAIL the personal data scan at .* refuses .*address\(es\) in tips\.jsonl\.gz", x)
                      for x in lines) and not any(ADDRESS in x.lower() for x in lines if "personal data scan" in x),
      f"RD3 published files that still hold an address FAIL, though their field says they were redacted (exit {rc}; "
      f"{[x for x in lines if x.startswith('FAIL')][:2]})")
old_dir = os.path.join(TMP, "old", "2026-12-07")
old_path = rewrite_manifest(raw_dir, old_dir, lambda m: (m.pop("redaction"), m.update(schema=snap.UNREDACTED_SCHEMA)))
old_sha = snap.sha256(open(old_path, "rb").read())
old_repo = rules_repo("old-repo")
old_status = status_text(old_path) + f"table: 2026-12-07 manifest={old_sha}\n"
publish(old_repo, old_dir, "2026-12-07", write(os.path.join(TMP, "STATUS.old.md"), old_status))
rc, lines = verify(address_world(), old_repo)
check(rc == 0 and any(x.startswith("NOTE") and "were not scanned for addresses" in x for x in lines),
      f"RD5 a snapshot taken before redaction still verifies, saying its files were not scanned (exit {rc}; "
      f"{[x for x in lines if not x.startswith('PASS')][:3]})")


def redact(out, status_in=None, root=None, **over):
    args = dict(root=root or old_repo, ref="HEAD", date="2026-12-07", out=out, rules_ref=None, prev_root=None,
                status_in=status_in or os.path.join(TMP, "STATUS.old.md"), status_out=out + ".STATUS.md",
                procedure_commit=EVALS_COMMIT, evals_root=EVALS, pinned_read=PINNED)
    return quiet(snap.cmd_redact, argparse.Namespace(**{**args, **over}))


fixed_dir = os.path.join(TMP, "fixed", "2026-12-07")
os.makedirs(os.path.dirname(fixed_dir))
rc, out, err = redact(fixed_dir)
fixed = snapshot_bytes(fixed_dir) if rc == 0 else {}
fixed_m = json.loads(fixed.get("manifest.json", b"{}"))
old_m = json.load(open(old_path, encoding="utf-8"))
check(rc_raw == 0 and any(names_address(d) for d in snapshot_bytes(old_dir).values()) and rc == 0 and fixed
      and not any(names_address(d) for d in (*fixed.values(), out.encode(), err.encode())),
      f"RD5 redact rewrites a published snapshot with no address left, and prints none (exits {rc_raw}, {rc}; "
      f"{err.strip()[-300:]})")
same_keys = ("schema", "date", "taken", "prev", "coord_build", "credential", "procedure", "state", "total_rows")
check(bool(fixed) and all(fixed_m.get(k) == old_m.get(k) for k in same_keys)
      and fixed_m["redaction"]["seed_manifest_sha256"] == old_sha
      and fixed_m["redaction"]["procedure"]["commit"] == EVALS_COMMIT
      and all(open(os.path.join(fixed_dir, n), "rb").read() == open(os.path.join(old_dir, n), "rb").read()
              for n in fixed if n != "manifest.json" and not fixed_m["redaction"]["files"][n]["changed"]),
      "RD5 redact keeps what the snapshot says of its take, its schema among it, and the bytes of each file it did not "
      f"change ({[k for k in same_keys if fixed_m.get(k) != old_m.get(k)]})")
fixed_status = open(fixed_dir + ".STATUS.md", encoding="utf-8").read() if fixed else ""
fixed_sha = snap.sha256(fixed.get("manifest.json", b""))
moved_lines = [(a, b) for a, b in zip(old_status.splitlines(), fixed_status.splitlines()) if a != b]
check(len(old_status.splitlines()) == len(fixed_status.splitlines()) and len(moved_lines) == 2
      and moved_lines[0][1] == moved_lines[0][0].replace(old_sha, fixed_sha) and moved_lines[1][1].startswith("chain: 1 "),
      f"RD5 redact changes the snapshot's own STATUS line and the chain line, nothing else ({len(moved_lines)})")
snap.Rules.refused = lambda self, data, path: 1
try:
    rc, _, err = redact(os.path.join(TMP, "unclean", "2026-12-07"))
finally:
    snap.Rules.refused = real_refused
check(rc == 2 and "address(es) in the redacted" in err and not os.path.exists(os.path.join(TMP, "unclean")),
      f"RD5 a rewrite the scan still refuses is not written (exit {rc})")
if fixed:
    publish(old_repo, fixed_dir, "2026-12-07", fixed_dir + ".STATUS.md")
rc, lines = verify(address_world(), old_repo)
fixed_rules, _ = snap.load_rules(PINNED, old_repo, fixed_m["redaction"]["commit"])
fixed_tips = [json.loads(x) for x in fixed.get("tips.jsonl.gz", b"").decode().splitlines()]
every_tip = [snap.compare_tip(address_world().coord_class()(None), r["requested_id"], r, fixed_rules)[0]
             for r in fixed_tips]  # verify samples five of the six
fixed_rules.close()
check(rc == 0 and any(x.startswith("PASS redaction procedure") for x in lines) and every_tip == ["PASS"] * 6,
      f"RD5 the rewritten snapshot verifies (exit {rc}; {every_tip}; {[x for x in lines if not x.startswith('PASS')][:3]})")
seedless = os.path.join(TMP, "seedless", "2026-12-07")
seedless_path = rewrite_manifest(fixed_dir, seedless, lambda m: m["redaction"].update(seed_manifest_sha256="0" * 63 + "7"))
seed_repo = rules_repo("seed-repo")
publish(seed_repo, old_dir, "2026-12-07", os.path.join(TMP, "STATUS.old.md"))
git(seed_repo, "fetch", "-q", old_repo, "main")
git(seed_repo, "reset", "-q", "--soft", "FETCH_HEAD")
publish(seed_repo, seedless, "2026-12-07", write(os.path.join(TMP, "STATUS.seed.md"), status_text(seedless_path)))
rc, lines = verify(address_world(), seed_repo)
check(rc == 1 and [x.split(";")[0] for x in lines if x.startswith("FAIL")]
      == ["FAIL redaction seed_manifest_sha256 " + "0" * 63 + "7"],
      f"RD5 a seed that is no manifest the history published is a FAIL (exit {rc}; "
      f"{[x for x in lines if x.startswith('FAIL')][:3]})")
real_own_git = snap.own_git
snap.own_git = lambda root, *a: (subprocess.CompletedProcess(a, 128, "", "fatal: no log") if "--no-follow" in a
                                 and a[-1].endswith("/manifest.json") and "--diff-filter=AM" in a else real_own_git(root, *a))
try:
    rc, lines = verify(address_world(), old_repo)
finally:
    snap.own_git = real_own_git
check(rc == 2 and any(x.startswith("UNREADABLE git log, asked for the commits that wrote") for x in lines)
      and not any(x.startswith("FAIL") for x in lines),
      f"RD5 a seed whose history git cannot list is UNREADABLE (exit {rc}; "
      f"{[x for x in lines if not x.startswith('PASS')][:3]})")

# Two reasons of one entry, each naming another address: [EMAIL-1] in both, and in the state reason that joins them
OTHER = ADDRESS.replace("jo.", "al.")


def two_reasons(manifest):
    manifest["files"]["slot-hours"].update(state="partial", reasons=[f"seen {ADDRESS}", f"seen {OTHER}"])
    _, held_rows = snap.check_entries(manifest["files"], lambda n: open(os.path.join(old_dir, n), "rb").read(),
                                      manifest["schema"])
    manifest["state"], manifest["state_reasons"] = snap.snapshot_state(
        manifest["files"], manifest["limit_units"], held_rows, manifest["coord_build"], manifest["schema"])


def stale_reasons(manifest):
    two_reasons(manifest)
    manifest["state_reasons"].append(f"by {ADDRESS}")


def odd_count(manifest):
    manifest["files"]["intake"]["detail_intake_class_unknown_by_reason"] = {f"held by {ADDRESS}": 1}


for label_r, change_r, needle_r in (("two", two_reasons, None), ("stale", stale_reasons, "its state and state_reasons are not"),
                                    ("count", odd_count, "held by [EMAIL-1]")):
    src_r = os.path.join(TMP, f"reasons-{label_r}", "2026-12-07")
    path_r, repo_r = rewrite_manifest(old_dir, src_r, change_r), rules_repo(f"reasons-repo-{label_r}")
    status_r = write(os.path.join(TMP, f"STATUS.reasons-{label_r}.md"), status_text(path_r))
    publish(repo_r, src_r, "2026-12-07", status_r)
    out_r = os.path.join(TMP, f"reasons-{label_r}-fixed", "2026-12-07")
    os.makedirs(os.path.dirname(out_r))
    rc, _, err = redact(out_r, status_in=status_r, root=repo_r)
    if needle_r:
        check(rc == 2 and needle_r in err and not names_address(err.encode()) and not os.path.exists(out_r),
              f"RD5 redact refuses a snapshot that is not its manifest's ({label_r}), naming no address (exit {rc}; "
              f"{err.strip()[-200:]})")
        continue
    said = json.load(open(os.path.join(out_r, "manifest.json"), encoding="utf-8"))["state_reasons"] if rc == 0 else []
    if rc == 0:
        publish(repo_r, out_r, "2026-12-07", out_r + ".STATUS.md")
    rc_v, lines = verify(address_world(), repo_r)
    check(rc == 0 and rc_v == 0 and "slot-hours (partial): seen [EMAIL-1]; seen [EMAIL-1]" in said,
          f"RD5 two reasons of one entry naming different addresses do not stop redact, and it verifies (exits {rc}, "
          f"{rc_v}; {said}; {err.strip()[-200:]}; {[x for x in lines if not x.startswith('PASS')][:3]})")
rc, lines = verify(address_world(), old_repo, evals_root=None)
check(rc == 2 and any("was rewritten by" in x for x in lines), f"RD5 without --evals-root it is UNREADABLE (exit {rc})")
unmerged_rules = rules_repo("rules-unmerged", scanner=open(SCANNER, encoding="utf-8").read() + "\n")
git(old_repo, "fetch", "-q", unmerged_rules, "main")  # another repository's rules, as an unmerged branch's are
elsewhere = git(unmerged_rules, "rev-parse", "HEAD")
rc, _, err = redact(os.path.join(TMP, "elsewhere", "2026-12-07"), status_in=fixed_dir + ".STATUS.md",
                    rules_ref=elsewhere)
check(rc == 2 and "is not in the history of" in err, f"RD5 rules --ref never held are refused (exit {rc}; {err.strip()[-160:]})")
rc, _, err = redact(os.path.join(TMP, "twice", "2026-12-07"), status_in=fixed_dir + ".STATUS.md")
check(rc == 2 and "already records a redaction" in err, f"RD5 a second redact is refused (exit {rc}; {err.strip()[-160:]})")
rc, _, err = redact(os.path.join(TMP, "stale", "2026-12-07"))
check(rc == 2 and "is not ledgers/horizon/STATUS.md as" in err, f"RD5 a stale --status-in is refused (exit {rc})")
rc, _, err = redact(os.path.join(TMP, "wrong", "2026-12-06"), date="2026-12-06",
                    status_in=fixed_dir + ".STATUS.md")
check(rc == 2 and "is not the newest snapshot" in err, f"RD5 a date that is not the newest is refused (exit {rc})")
rc, _, err = redact(os.path.join(TMP, "clean", "2026-12-07"), root=red_repo, rules_ref=RULES_COMMIT,
                    status_in=os.path.join(TMP, "STATUS.red.md"))
check(rc == 2 and "already records a redaction" in err and not os.path.exists(os.path.join(TMP, "clean")),
      f"RD5 a snapshot take redacted is refused, and nothing is written (exit {rc})")

# RD6: scan, which the weekly run asks before it prints a publish plan
clean_file, dirty_file = write(os.path.join(TMP, "clean.txt"), ALLOWED), write(os.path.join(TMP, "dirty.txt"), ADDRESS)
for files_c, ref_c, rc_want in (([clean_file], "HEAD", 0), ([clean_file, dirty_file], "HEAD", 1),
                                ([clean_file], "refs/heads/none", 2), ([dirty_file + ".none"], "HEAD", 2)):
    rc, out, _ = quiet(snap.cmd_scan, argparse.Namespace(root=RULES_ROOT, ref=ref_c, pinned_read=PINNED, file=[
        f"a/{os.path.basename(f)}={f}" for f in files_c]))
    check(rc == rc_want and ADDRESS not in out and (rc != 1 or "REFUSED a/dirty.txt: 1" in out),
          f"RD6 scan exits {rc_want}, naming paths alone (exit {rc}; {out.strip()[:120]})")

if os.environ.get("SNAPTEST_KEEP"):  # keep the e2e snapshot, for snapshot_ledger.py to run against
    shutil.copytree(s1, os.path.join(os.environ["SNAPTEST_KEEP"], "2026-12-07"), dirs_exist_ok=True)
    # and the e2e verify run, as the publish saves one: verify's lines, then the `exit <n>` line
    with open(os.path.join(os.environ["SNAPTEST_KEEP"], "verify-e2e.out"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(E2E_VERIFY[1]) + f"\nexit {E2E_VERIFY[0]}\n")
shutil.rmtree(TMP)
print(f"{len(FAILS)} failure(s)")
sys.exit(1 if FAILS else 0)
