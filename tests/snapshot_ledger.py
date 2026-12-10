"""Offline test of snapshot.py's ledger half: status chaining, header keeping, --prev-root, verify.

Builds a throwaway git repo holding a real snapshot directory, then exercises the
script against it. Usage: python3 -I snapshot_ledger.py <snapshot.py> <snapshot dir> [--published <snapshot.py>]
[--verify [--evals-root <qontinui-factory-evals checkout>]] (tests/test_snapshot_suites.py runs it under pytest;
<snapshot dir> is a complete snapshot directory, such as the one snapshot_fixes.py writes under SNAPTEST_KEEP;
--published names the bytes that took it, when they are not <snapshot.py>, and is what a horizon-snapshot/8 snapshot's
verify reads off the throwaway repo; --verify also runs `verify`, which re-reads 5 tips and 5 units from coord, and
reads a horizon-snapshot/9 snapshot's procedure from --evals-root at the commit its manifest names). pinned-read.sh
is found as snapshot_fixes.py finds it ($SNAPTEST_PINNED_READ,
else qontinui-claude-config/scripts/lib/pinned-read.sh above this file or above <snapshot.py>). Scratch goes under
$TMPDIR, and git runs with no config but each repository's own and no excludes or attributes file from outside it
(isolate_git). Exits 0 when every check passes, 1 when any fails."""
import gzip
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile

script, snap_dir = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
run_verify = "--verify" in sys.argv
# The script the throwaway repo publishes: the bytes that TOOK the snapshot (its manifest names
# their sha256), which may be older than the script under test.
published = os.path.abspath(sys.argv[sys.argv.index("--published") + 1]) if "--published" in sys.argv else script
evals_root = os.path.abspath(sys.argv[sys.argv.index("--evals-root") + 1]) if "--evals-root" in sys.argv else None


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
    but the repository's own and no excludes or attributes file from outside it, as test_fixes.py does: the box's
    global or system config can sign commits or install hooks, its per-user excludes and attributes can keep a
    snapshot's .gz files out of `git add -A` or rewrite a CRLF file's blob, and no check here is about any of that. So
    core.excludesFile and core.attributesFile are the empty /dev/null at command scope, and GIT_ATTR_NOSYSTEM drops
    the system attributes. A GIT_* variable the caller set is dropped first, and the identity is set. Repos are made
    by init_repo, with --template= and --object-format=sha1, and two defaults set once the scratch directory exists
    make either pin a check: git's default object format is SHA-256 (GIT_DEFAULT_HASH, Git 3.0's stated default),
    whose 64-hex shas snapshot.py refuses, and the default template (GIT_TEMPLATE_DIR) holds a pre-commit hook that
    refuses every commit."""
    for key in [k for k in os.environ if k.startswith("GIT_")]:
        del os.environ[key]
    os.environ.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_ATTR_NOSYSTEM="1",
                      GIT_CONFIG_COUNT="2", GIT_CONFIG_KEY_0="core.excludesFile", GIT_CONFIG_VALUE_0=os.devnull,
                      GIT_CONFIG_KEY_1="core.attributesFile", GIT_CONFIG_VALUE_1=os.devnull, GIT_AUTHOR_NAME="t",
                      GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")


PINNED = find_pinned_read(__file__, script)
isolate_git()
spec = importlib.util.spec_from_file_location("snap", script)
snap = importlib.util.module_from_spec(spec)
spec.loader.exec_module(snap)
fails = []

def check(ok, what):
    print(("PASS " if ok else "FAIL ") + what)
    if not ok:
        fails.append(what)

def git(repo, *a):
    return subprocess.run(["git", "-C", repo, *a], check=True, stdout=subprocess.PIPE, text=True).stdout.strip()

def init_repo(repo):
    """The one way this suite makes a repository: no template, so no hook, and SHA-1, whatever git's defaults are."""
    git(repo, "init", "-q", "--template=", "--object-format=sha1", "-b", "main")

FIRST_ONTO_NONE = object()

def status(status_in, status_out, snapshot_dir, root=None, new_chain=False, replaces=FIRST_ONTO_NONE):
    """status through the CLI. replaces left out is none for a snapshot that starts a chain and absent for a chained
    one; the checks of --replaces itself give it (None: absent)."""
    if replaces is FIRST_ONTO_NONE:
        try:
            starts = json.load(open(os.path.join(snapshot_dir, "manifest.json"))).get("prev") is None
        except (OSError, ValueError, AttributeError):
            starts = False
        replaces = "none" if starts else None
    extra = ["--root", root, "--ref", "HEAD", "--pinned-read", PINNED] if root else []
    extra += ["--new-chain"] if new_chain else []
    extra += ["--replaces", replaces] if replaces is not None else []
    return subprocess.run([sys.executable, "-I", script, "status", "--status-in", status_in, "--status-out",
                           status_out, "--snapshot-dir", snapshot_dir, *extra], stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True)

with tempfile.TemporaryDirectory() as tmp:
    # The two defaults isolate_git's docstring names, which init_repo must override.
    os.makedirs(f"{tmp}/hostile-template/hooks")
    with open(f"{tmp}/hostile-template/hooks/pre-commit", "w") as fh:
        fh.write("#!/bin/sh\nexit 1\n")
    os.chmod(f"{tmp}/hostile-template/hooks/pre-commit", 0o755)
    os.environ.update(GIT_DEFAULT_HASH="sha256", GIT_TEMPLATE_DIR=f"{tmp}/hostile-template")
    manifest = json.load(open(os.path.join(snap_dir, "manifest.json")))
    date = manifest["date"]
    sha1 = snap.sha256(open(os.path.join(snap_dir, "manifest.json"), "rb").read())

    # 0. the suite's git reads no config but the repository's own: under a global config (HOME) and a system config
    # (GIT_CONFIG_SYSTEM) that each sign with /bin/false and run a failing pre-commit hook, a commit in a repo made as
    # the steps below make theirs lands (R16/A-5: a box with no system config of its own exercises the system half
    # only through the planted one). R17/PA-1 and PA-2: and under per-user excludes and attributes, in both places git
    # looks ($XDG_CONFIG_HOME/git/, else ~/.config/git/), that ignore *.gz and rewrite a CRLF file's blob, every file
    # lands byte for byte; no variable points the system attributes elsewhere, so GIT_ATTR_NOSYSTEM is checked set.
    # R18/A4 and A9: the repos are made by init_repo, the steps' own maker, and under the SHA-256 default and the
    # hostile default template each is SHA-1 and starts with no hook
    hostile = f"{tmp}/hostile-home"
    os.makedirs(f"{hostile}/hooks")
    with open(f"{hostile}/hooks/pre-commit", "w") as fh:
        fh.write("#!/bin/sh\nexit 1\n")
    os.chmod(f"{hostile}/hooks/pre-commit", 0o755)
    with open(f"{hostile}/.gitconfig", "w") as fh:
        fh.write(f"[commit]\n\tgpgsign = true\n[gpg]\n\tprogram = /bin/false\n[core]\n\thooksPath = {hostile}/hooks\n")
    with open(f"{tmp}/hostile-system.gitconfig", "w") as fh:
        fh.write(f"[commit]\n\tgpgsign = true\n[gpg]\n\tprogram = /bin/false\n[core]\n\thooksPath = {hostile}/hooks\n")
    for base in (f"{hostile}/.config", f"{tmp}/hostile-xdg"):
        os.makedirs(f"{base}/git")
        with open(f"{base}/git/ignore", "w") as fh:
            fh.write("*.gz\n")
        with open(f"{base}/git/attributes", "w") as fh:
            fh.write("* text=auto eol=crlf\n")
    iso_files = {"x.jsonl.gz": gzip.compress(b'{"x": 1}\n', mtime=0), "STATUS.md": b"line one\r\nline two\r\n"}
    arms = (("~/.config/git", None), ("$XDG_CONFIG_HOME/git", f"{tmp}/hostile-xdg"))
    saved_env = {key: os.environ.get(key) for key in ("HOME", "XDG_CONFIG_HOME", "GIT_CONFIG_SYSTEM")}
    iso, iso_hooks, iso_formats = [], [], []
    os.environ["HOME"] = hostile
    os.environ["GIT_CONFIG_SYSTEM"] = f"{tmp}/hostile-system.gitconfig"
    try:
        for arm, xdg in arms:
            if xdg is None:
                os.environ.pop("XDG_CONFIG_HOME", None)
            else:
                os.environ["XDG_CONFIG_HOME"] = xdg
            iso_repo = f"{tmp}/iso-{'xdg' if xdg else 'home'}"
            os.makedirs(iso_repo)
            init_repo(iso_repo)
            for name, data in iso_files.items():
                with open(f"{iso_repo}/{name}", "wb") as fh:
                    fh.write(data)
            git(iso_repo, "add", "-A")
            try:
                git(iso_repo, "commit", "-q", "-m", "x")
                kept = [name for name, data in iso_files.items()
                        if subprocess.run(["git", "-C", iso_repo, "cat-file", "blob", f"HEAD:{name}"],
                                          capture_output=True).stdout == data]
                iso.append(f"{arm}: landed, {len(kept)} of {len(iso_files)} files byte for byte")
            except subprocess.CalledProcessError as exc:
                iso.append(f"{arm}: refused (exit {exc.returncode})")
            hooks_dir = f"{iso_repo}/.git/hooks"
            iso_hooks += sorted(os.listdir(hooks_dir)) if os.path.isdir(hooks_dir) else []
            iso_formats.append(git(iso_repo, "rev-parse", "--show-object-format"))
        scopes = subprocess.run(["git", "-C", iso_repo, "config", "--list", "--show-scope"], check=True,
                                capture_output=True, text=True).stdout.splitlines()
        attr_nosystem = os.environ.get("GIT_ATTR_NOSYSTEM")
    finally:
        for key, value in saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    command = sorted(line for line in scopes if not line.startswith("local\t"))
    check(iso == [f"{arm}: landed, {len(iso_files)} of {len(iso_files)} files byte for byte" for arm, _ in arms]
          and scopes and command == [f"command\tcore.attributesfile={os.devnull}",
                                     f"command\tcore.excludesfile={os.devnull}"] and attr_nosystem == "1"
          and iso_hooks == [] and iso_formats == ["sha1"] * len(arms),
          "R14/T-1 under a global and a system config that sign with /bin/false and run a failing pre-commit hook, "
          "and per-user excludes and attributes (under ~/.config/git and under $XDG_CONFIG_HOME/git) that ignore "
          "*.gz and rewrite line endings, the suite's commit lands with every file byte for byte, and its git reads "
          "only the repository's own config and the suite's two command-scope settings, the system attributes "
          "dropped, and its repos, under a SHA-256 default and a default template with a failing hook, are SHA-1 and "
          f"start with no hook ({iso}; {[line.split(chr(9))[0] for line in scopes]}; GIT_ATTR_NOSYSTEM={attr_nosystem}; "
          f"{iso_hooks}; {iso_formats})")

    # 1. a fresh STATUS.md, at a ref that holds none: what --status-in new stands for, which status reads --root to show
    no_status = f"{tmp}/no-status"
    os.makedirs(no_status)
    init_repo(no_status)
    git(no_status, "commit", "-q", "--allow-empty", "-m", "a ref that holds no STATUS.md")
    r = status("new", f"{tmp}/STATUS.md", snap_dir, root=no_status)
    check(r.returncode == 0, f"status new exits 0 (got {r.returncode}: {r.stderr.strip()[:200]})")
    if not os.path.exists(f"{tmp}/STATUS.md"):
        # Every later step chains onto this file: with none, the rest cannot run, and that is the failure.
        print(f"{len(fails)} failure(s); status wrote no STATUS.md, so no later step can run")
        sys.exit(1)
    text = open(f"{tmp}/STATUS.md").read()
    lines = text.splitlines()
    snap_lines = [ln for ln in lines if ln.startswith("snapshot: ")]
    check(len(snap_lines) == 1 and f"manifest={sha1} prev=none" in snap_lines[0],
          "one snapshot line naming the manifest sha and prev=none")
    check(sum(1 for ln in lines if ln.startswith("chain: 1 snapshots, verified ")) == 1, "one chain line, n=1")
    check(lines.index(snap_lines[0]) + 1 == next(i for i, ln in enumerate(lines) if ln.startswith("chain: ")),
          "the chain line follows the last snapshot line")

    # the published layout the later status calls verify the chain against: the first snapshot
    repo = f"{tmp}/dev-notes"
    os.makedirs(f"{repo}/ledgers/horizon/snapshots")
    init_repo(repo)
    shutil.copytree(snap_dir, f"{repo}/ledgers/horizon/snapshots/{date}")
    shutil.copy(f"{tmp}/STATUS.md", f"{repo}/ledgers/horizon/STATUS.md")
    shutil.copy(published, f"{repo}/ledgers/horizon/snapshot.py")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "snapshot")

    # 2. the same date twice is refused: a manifest that chains onto the first (prev = its sha), in a
    # directory named by that same date, so only the duplicate-date check can refuse it
    again = f"{tmp}/again/{date}"
    shutil.copytree(snap_dir, again)
    with open(f"{again}/manifest.json", "w") as fh:
        json.dump(dict(manifest, prev=sha1), fh, sort_keys=True, indent=2)
    r = status(f"{tmp}/STATUS.md", f"{tmp}/STATUS.again.md", again, root=repo)
    check(r.returncode == 2 and "already has a snapshot line" in r.stderr and not os.path.exists(f"{tmp}/STATUS.again.md"),
          f"a second line for one date is refused, for that reason ({r.stderr.strip()[-160:]})")
    r = status(f"{tmp}/STATUS.md", f"{tmp}/STATUS.noroot.md", again)
    check(r.returncode == 2 and "give --root" in r.stderr, "status with an earlier line and no --root is refused")

    # 3. another phase created STATUS.md first with one line of its own
    with open(f"{tmp}/STATUS.reg.md", "w") as fh:
        fh.write("registration: definitions 0000 commit=abc\n")
    r = status(f"{tmp}/STATUS.reg.md", f"{tmp}/STATUS.reg.out.md", snap_dir)
    reg = open(f"{tmp}/STATUS.reg.out.md").read().splitlines() if r.returncode == 0 else []
    check(r.returncode == 0 and reg[0] == snap.STATUS_HEADER.splitlines()[0]
          and "registration: definitions 0000 commit=abc" in reg
          and any(ln.startswith("snapshot: ") for ln in reg) and any(ln.startswith("chain: 1 ") for ln in reg),
          "a STATUS.md another phase created keeps its line and gains the header, snapshot and chain lines")

    # 3b. another phase created STATUS.md first under a title of its own (Phase 2's shape)
    with open(f"{tmp}/STATUS.p2.md", "w") as fh:
        fh.write("# Horizon programme status\n\nregistration: definitions 0000 commit=abc\n")
    r = status(f"{tmp}/STATUS.p2.md", f"{tmp}/STATUS.p2.out.md", snap_dir)
    p2 = open(f"{tmp}/STATUS.p2.out.md").read().splitlines() if r.returncode == 0 else []
    first_snap = next((i for i, ln in enumerate(p2) if ln.startswith("snapshot: ")), -1)
    check(r.returncode == 0 and p2[:2] == ["# Horizon programme status", ""]
          and [ln for ln in p2 if ln.startswith("# ")] == ["# Horizon programme status"]
          and "registration: definitions 0000 commit=abc" in p2
          and 0 <= p2.index("registration: definitions 0000 commit=abc") < first_snap
          and any(ln.startswith("chain: 1 ") for ln in p2),
          "a STATUS.md another phase created under its own title keeps the title and its line, and gains "
          "the snapshot and chain lines")

    # 3c. a new chain through the CLI keeps another phase's lines and drops the earlier chain's
    with open(f"{tmp}/STATUS.nc.md", "w") as fh:
        fh.write("# Horizon programme status\n\nregistration: definitions 0000 commit=abc\n"
                 "snapshot: 2000-01-03 manifest=" + "a" * 64 + " prev=none rows=5\n"
                 "chain: 1 snapshots, verified 2000-01-03T00:00:00Z\n")
    r = status(f"{tmp}/STATUS.nc.md", f"{tmp}/STATUS.nc.out.md", snap_dir, new_chain=True, replaces="a" * 64)
    nc = open(f"{tmp}/STATUS.nc.out.md").read().splitlines() if r.returncode == 0 else []
    check(r.returncode == 0 and "registration: definitions 0000 commit=abc" in nc
          and not any(ln.startswith("snapshot: 2000-01-03 ") for ln in nc)
          and sum(ln.startswith("snapshot: ") for ln in nc) == 1 and any(ln.startswith("chain: 1 ") for ln in nc),
          f"status --new-chain through the CLI keeps another phase's line and replaces the earlier chain "
          f"({r.stderr.strip()[-160:]})")
    r_bad = status(f"{tmp}/STATUS.nc.md", f"{tmp}/STATUS.nc3.out.md", snap_dir, new_chain=True, replaces="a" * 63)
    check(r_bad.returncode == 2 and "--replaces" in r_bad.stderr and not os.path.exists(f"{tmp}/STATUS.nc3.out.md"),
          f"R25/PA1 status refuses a --replaces that is no manifest sha256 or none, writing nothing "
          f"({r_bad.stderr.strip()[-120:]})")
    r_up = status(f"{tmp}/STATUS.nc.md", f"{tmp}/STATUS.nc4.out.md", snap_dir, new_chain=True, replaces="A" * 64)
    check(r_up.returncode == 2 and "argument --replaces: a manifest sha256" in r_up.stderr and not os.path.exists(f"{tmp}/STATUS.nc4.out.md"),
          f"R26/A4 status refuses an uppercase --replaces through the CLI ({r_up.stderr.strip()[-120:]})")
    r = status(f"{tmp}/STATUS.nc.md", f"{tmp}/STATUS.nc2.out.md", snap_dir, replaces="a" * 64)
    check(r.returncode == 2 and "give --new-chain" in r.stderr,
          "without --new-chain, a first snapshot onto the STATUS.md holding the chain --replaces names is refused naming "
          "the flag")

    # 4. a second snapshot chains onto the first
    snap2 = f"{tmp}/snap2/2099-01-01"  # a snapshot directory is named by its date
    shutil.copytree(snap_dir, snap2)
    m2 = dict(manifest, date="2099-01-01", prev=sha1)
    with open(f"{snap2}/manifest.json", "w") as fh:
        json.dump(m2, fh, sort_keys=True, indent=2)
    r = status(f"{tmp}/STATUS.md", f"{tmp}/STATUS.2.md", snap2, root=repo)
    s2 = open(f"{tmp}/STATUS.2.md").read().splitlines() if r.returncode == 0 else []
    check(r.returncode == 0 and sum(1 for ln in s2 if ln.startswith("snapshot: ")) == 2
          and sum(1 for ln in s2 if ln.startswith("chain: 2 snapshots")) == 1
          and sum(1 for ln in s2 if ln.startswith("chain: ")) == 1,
          f"a second snapshot chains: 2 lines, chain n=2 ({r.stderr.strip()[-160:]})")
    # 4b. T9-2: lines another phase wrote after the chain line, and between the last snapshot line and the chain
    # line, are kept byte for byte by a weekly status, in their order; only the chain line is rewritten
    base_lines = open(f"{tmp}/STATUS.md", encoding="utf-8", newline="").read().split("\n")
    chain_at = next(i for i, ln in enumerate(base_lines) if ln.startswith("chain: "))
    between, after = "phase-5: a line between the snapshot and chain lines", "phase-4: a line after the chain line \u00e9"
    tail_in = base_lines[:chain_at] + [between, base_lines[chain_at], after] + base_lines[chain_at + 1:]
    with open(f"{tmp}/STATUS.tail.md", "w", encoding="utf-8", newline="") as fh:
        fh.write("\n".join(tail_in))
    r = status(f"{tmp}/STATUS.tail.md", f"{tmp}/STATUS.tail.out.md", snap2, root=repo)
    tail_out = (open(f"{tmp}/STATUS.tail.out.md", encoding="utf-8", newline="").read().split("\n")
                if r.returncode == 0 else [])
    kept = [ln for ln in tail_out if not ln.startswith(("snapshot: ", "chain: "))]
    snap_at = [i for i, ln in enumerate(tail_out) if ln.startswith("snapshot: ")]
    chain_out = [i for i, ln in enumerate(tail_out) if ln.startswith("chain: ")]
    check(r.returncode == 0 and kept == [ln for ln in tail_in if not ln.startswith(("snapshot: ", "chain: "))]
          and len(snap_at) == 2 and snap_at[1] == snap_at[0] + 1 and chain_out == [snap_at[1] + 1]
          and tail_out[chain_out[0]].startswith("chain: 2 snapshots, verified "),
          f"T9-2 a weekly status keeps a line after the chain line and one between the snapshot and chain lines, byte "
          f"for byte and in order, and writes the new snapshot line under the last one and the chain line right below "
          f"it ({r.stderr.strip()[-160:]})")
    m3 = dict(manifest, date="2099-01-02", prev="f" * 64)
    snap3 = f"{tmp}/snap3/2099-01-02"
    shutil.copytree(snap_dir, snap3)
    with open(f"{snap3}/manifest.json", "w") as fh:
        json.dump(m3, fh)
    r = status(f"{tmp}/STATUS.2.md", f"{tmp}/STATUS.3.md", snap3, root=repo)
    check(r.returncode == 2 and "the chain STATUS.md holds does not verify" in r.stderr,
          "a STATUS.md naming a snapshot that is not published at the ref is refused (its chain does not verify)")
    r = status(f"{tmp}/STATUS.md", f"{tmp}/STATUS.3.md", snap3, root=repo)
    check(r.returncode == 2 and "does not equal the last STATUS snapshot" in r.stderr,
          "a manifest whose prev is not the last line's manifest is refused, for that reason")
    misnamed = f"{tmp}/misnamed/2099-01-03"
    shutil.copytree(snap2, misnamed)
    r = status(f"{tmp}/STATUS.2.md", f"{tmp}/STATUS.4.md", misnamed)
    check(r.returncode == 2 and "not named by the manifest's date" in r.stderr and not os.path.exists(f"{tmp}/STATUS.4.md"),
          "a snapshot directory not named by its manifest's date is refused")

    # 5. --prev-root and verify against the git repo holding the published layout
    with tempfile.TemporaryDirectory() as dest:
        dirs, why = snap.fetch_prev(repo, "HEAD", PINNED, dest)
        check(len(dirs) == 1 and os.path.basename(dirs[0]) == date, f"fetch_prev finds {date} ({why or dirs})")
        if dirs:
            prev = snap.load_prev(dirs)
            check(prev.sha == sha1 and len(prev.ids) > 0 and prev.gap is None
                  and prev.tenant == manifest["credential"]["tenant_id"],
                  f"load_prev: manifest sha matches, {len(prev.ids)} tip ids, tenant {prev.tenant} ({prev.note})")
    # load_prev: a previous snapshot with no tips file carries no ids; a tips file its manifest does not name is refused
    notips = f"{tmp}/notips"
    shutil.copytree(snap_dir, notips)
    mm = json.load(open(f"{notips}/manifest.json"))
    mm["files"]["tips"].update(path=None, sha256=None, sha256_gz=None, state="UNKNOWN")
    with open(f"{notips}/manifest.json", "w") as fh:
        json.dump(mm, fh)
    prev = snap.load_prev([notips])
    check(prev.ids == [] and prev.gap is not None and "no tips file" not in prev.note,
          f"load_prev with no tips file carries no ids and names the gap ({prev.gap})")
    badtips = f"{tmp}/badtips"
    shutil.copytree(snap_dir, badtips)
    with open(f"{badtips}/{manifest['files']['tips']['path']}", "ab") as fh:
        fh.write(b"x")
    try:
        snap.load_prev([badtips])
        check(False, "load_prev refuses a tips file that does not match its manifest entry")
    except ValueError:
        check(True, "load_prev refuses a tips file that does not match its manifest entry")
    # stable_sample: reproducible, distinct, bounded
    a = snap.stable_sample(list(range(100)), 5, "seed")
    check(a == snap.stable_sample(list(range(100)), 5, "seed") and len(set(a)) == 5
          and snap.stable_sample([1, 2], 5, "seed") in ([1, 2], [2, 1]), f"stable_sample reproducible and distinct ({a})")
    # a STATUS line naming a different manifest sha is refused
    bad = open(f"{repo}/ledgers/horizon/STATUS.md").read().replace(sha1, "0" * 64)
    with open(f"{repo}/ledgers/horizon/STATUS.md", "w") as fh:
        fh.write(bad)
    git(repo, "commit", "-q", "-am", "tamper")
    with tempfile.TemporaryDirectory() as dest:
        dirs, why = snap.fetch_prev(repo, "HEAD", PINNED, dest)
        check(dirs == [] and "does not hash" in why, f"fetch_prev refuses a manifest its line does not name ({why})")
    git(repo, "revert", "--no-edit", "HEAD")
    # fetch_prev: a manifest whose tips entry names another source's file is refused, even on a chain that verifies
    pub = f"{repo}/ledgers/horizon/snapshots/{date}/manifest.json"
    moved = json.loads(open(pub, "rb").read())
    moved["files"]["tips"]["path"] = "interventions.jsonl.gz"
    moved_bytes = (json.dumps(moved, sort_keys=True, indent=2) + "\n").encode()
    with open(pub, "wb") as fh:
        fh.write(moved_bytes)
    relinked = open(f"{repo}/ledgers/horizon/STATUS.md").read().replace(sha1, snap.sha256(moved_bytes))
    with open(f"{repo}/ledgers/horizon/STATUS.md", "w") as fh:
        fh.write(relinked)
    git(repo, "commit", "-q", "-am", "point tips at another source's file")
    with tempfile.TemporaryDirectory() as dest:
        dirs, why = snap.fetch_prev(repo, "HEAD", PINNED, dest)
        check(dirs == [] and "names tips path 'interventions.jsonl.gz', not tips.jsonl.gz" in why,
              f"A6 fetch_prev refuses a manifest whose tips entry names another source's file ({why})")
    git(repo, "revert", "--no-edit", "HEAD")
    def verify():
        return subprocess.run([sys.executable, "-I", script, "verify", "--root", repo, "--ref", "HEAD", "--date",
                               date, "--pinned-read", PINNED, *(["--evals-root", evals_root] if evals_root else [])],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    if run_verify:
        if snap.sha256(open(published, "rb").read()) != manifest["procedure"]["sha256"]:
            print("NOTE verify's procedure check will FAIL: the published script is not the bytes that took it")
        r = verify()
        print(r.stdout.rstrip())
        check(r.returncode == 0, f"verify exits 0 (got {r.returncode}; stderr {r.stderr.strip()[-300:]})")
        # a STATUS line whose rows= is not the manifest's sum fails
        st = open(f"{repo}/ledgers/horizon/STATUS.md").read()
        with open(f"{repo}/ledgers/horizon/STATUS.md", "w") as fh:
            fh.write(st.replace(" rows=", " rows=1", 1))
        git(repo, "commit", "-q", "-am", "tamper rows")
        r = verify()
        check(r.returncode == 1 and any(ln.startswith("FAIL STATUS rows=") for ln in r.stdout.splitlines()),
              f"verify fails a STATUS rows= that is not the manifest's sum (exit {r.returncode})")
        git(repo, "revert", "--no-edit", "HEAD")
        # a snapshot file absent from the ref is a FAIL (MISSING_AT_REF), never UNREADABLE
        git(repo, "rm", "-q", f"ledgers/horizon/snapshots/{date}/{manifest['files']['red-main']['path']}")
        git(repo, "commit", "-q", "-m", "drop a file")
        r = verify()
        check(r.returncode == 1 and any("MISSING_AT_REF" in ln and ln.startswith("FAIL") for ln in r.stdout.splitlines()),
              f"verify fails a file missing at the ref (exit {r.returncode})")
        git(repo, "revert", "--no-edit", "HEAD")

print(f"{len(fails)} failure(s)")
sys.exit(1 if fails else 0)
