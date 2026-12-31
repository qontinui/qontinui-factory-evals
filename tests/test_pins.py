"""pins/ratified.py: each of the four states of DEFINITIONS.md section 2, and the live door."""

from __future__ import annotations

import base64
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from pins import ratified

ROOT = Path(__file__).resolve().parents[1]

Q1 = ratified.FIRST_QUESTION
Q2 = "11111111-2222-4333-8444-555555555555"
DOCS = {name: {"version": v, "sha256": sha} for name, (v, sha) in ratified.SET_2026_12_07.items()}


def reads(*answers, docs=DOCS, extra_questions=()):
    qs = [{"id": Q1, "set": {k: list(v) for k, v in ratified.SET_2026_12_07.items()}, "answer": answers[0]}]
    qs += list(extra_questions)
    return {"owner_tenant": "t", "documents": docs, "questions": qs}


def test_pending_reads_in_session():
    r = ratified.decide(reads({"status": "pending"}))
    assert r["state"] == ratified.IN_SESSION and r["drift"] == 0


def test_answered_b_reads_in_session():
    assert ratified.decide(reads({"status": "answered", "response": "B", "actor_class": "human"}))["state"] \
        == ratified.IN_SESSION


def answered_a(**fields):
    return reads({"status": "answered", "response": "A", **fields})


def test_a_with_actor_class_human_is_proven():
    r = ratified.decide(answered_a(actor_class="human", answered_by="unknown"))
    assert r["state"] == ratified.PROVEN
    assert r["reasons"] == [f"newest A: question {Q1}, actor_class 'human'"]


def test_a_with_actor_class_unknown_is_not_proven_whatever_answered_by_says():
    # `answered_by` is free text: the questions page writes the operator's email into it.
    for who in ("unknown", "op@example.com", "agent:abc"):
        r = ratified.decide(answered_a(actor_class="unknown", answered_by=who))
        assert r["state"] == ratified.NOT_PROVEN, who
        assert r["reasons"] == [f"newest A: question {Q1}, actor_class 'unknown'"]


def test_a_with_a_null_actor_class_is_unknown_and_says_why():
    r = ratified.decide(answered_a(actor_class=None, actor_class_unknown_reason="no_operator_input_row"))
    assert r["state"] == ratified.UNKNOWN
    assert "actor_class" in r["reasons"][0] and "no_operator_input_row" in r["reasons"][0]


def test_an_unrecognised_actor_class_is_unknown():
    for actor_class in ("", "automated", "Human", True, 1, ["human"], {"human": True}):
        r = ratified.decide(answered_a(actor_class=actor_class, answered_by="op@example.com"))
        assert r["state"] == ratified.UNKNOWN, actor_class


def test_withdrawn_question_is_unknown():
    assert ratified.decide(reads({"status": "withdrawn"}))["state"] == ratified.UNKNOWN


def test_unparseable_question_line_is_unknown():
    qs = ratified.parse_status("ratification-question: 5610F541-18AB-40A0-BA00-DA40C30EA939 note\n")
    assert qs[-1]["unparseable"]
    r = ratified.decide({"documents": DOCS, "questions": [
        {**qs[0], "answer": {"status": "pending"}}, {**qs[-1], "answer": None}]})
    assert r["state"] == ratified.UNKNOWN


def test_unreadable_answer_is_unknown():
    assert ratified.decide(reads(None))["state"] == ratified.UNKNOWN


def test_no_question_is_unknown():
    assert ratified.decide({"questions": []})["state"] == ratified.UNKNOWN


def test_absent_door_record_is_unknown():
    # What coord serves until it serves `actor_class`; an email in `answered_by` proves nothing.
    for fields in ({}, {"answered_by": "unknown"}, {"answered_by": "op@example.com"}):
        r = ratified.decide(answered_a(**fields))
        assert r["state"] == ratified.UNKNOWN, fields
        assert "op@example.com" not in json.dumps(r)


def test_answer_neither_a_nor_b_is_unknown():
    assert ratified.decide(reads({"status": "answered", "response": "C", "actor_class": "human"}))["state"] \
        == ratified.UNKNOWN


def test_newest_a_ratifying_another_horizon_version_is_unknown():
    later = {"id": Q2, "set": {"success_metric/autonomous-task-horizon": [2, "a" * 64]},
             "answer": {"status": "answered", "response": "A", "actor_class": "human"}}
    r = ratified.decide(reads({"status": "pending"}, extra_questions=[later]))
    assert r["state"] == ratified.UNKNOWN
    assert "other than the embedded v1" in r["reasons"][0]


def test_drift_counts_edits_since_ratification():
    docs = dict(DOCS)
    docs["initiative/current-initiative"] = {"version": 25, "sha256": "b" * 64}
    r = ratified.decide(reads({"status": "pending"}, docs=docs))
    assert r["drift"] == 3
    assert r["documents"]["initiative/current-initiative"]["body_matches"] is False


def test_unreadable_document_makes_drift_unknown():
    docs = dict(DOCS)
    docs["product_intent/vision"] = None
    assert ratified.decide(reads({"status": "pending"}, docs=docs))["drift"] is None


def test_status_lines_are_parsed_in_order():
    text = (f"registration: x\nratification-question: {Q2} "
            f"set=success_metric/autonomous-task-horizon@1:{'c' * 64}\n"
            "ratification-question: 22222222-2222-4222-8222-222222222222\n")
    qs = ratified.parse_status(text)
    assert [q["id"] for q in qs] == [Q1, Q2, "22222222-2222-4222-8222-222222222222"]
    assert qs[1]["set"] == {"success_metric/autonomous-task-horizon": [1, "c" * 64]}
    assert qs[2]["set"] is None


def test_cli_offline(tmp_path):
    p, out = tmp_path / "reads.json", tmp_path / "pins.json"
    for given, state in ((reads({"status": "pending"}), ratified.IN_SESSION),
                         (answered_a(actor_class="human"), ratified.PROVEN)):
        p.write_text(json.dumps(given))
        assert ratified.main(["--reads", str(p), "--out", str(out)]) == 0
        assert json.loads(out.read_text())["state"] == state



# --- the live door: POST <coord>/mcp under a bearer passed in --------------------

TENANT = "0b7e6a2c-1d2e-4f30-8a4b-5c6d7e8f9a0b"


def jwt(**claims):
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")
    return f"{enc({'alg': 'none'})}.{enc(claims)}.sig"


BEARER = jwt(tenant_id=TENANT, sub="device")


class StubCoord:
    """A local `/mcp` door: answers coord_get_prompt_document and coord_get_answer as coord does."""

    def __init__(self, mode="ok"):
        self.mode, self.requests = mode, []
        stub = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def parse_request(self):
                # coord's edge (Cloudflare) answers urllib's default client name 403, error 1010, on every route.
                if not super().parse_request():
                    return False
                if self.headers.get("User-Agent", "").startswith("Python-urllib"):
                    self.send_error(403, "error code: 1010")
                    return False
                return True

            def do_POST(self):
                msg = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                stub.requests.append({"path": self.path, "auth": self.headers.get("Authorization"), "msg": msg})
                status, body = stub.answer(self.path, msg)
                raw = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def answer(self, path, msg):
        if self.mode == "down":
            return 503, {"error": "unavailable"}
        if path != "/mcp" or self.requests[-1]["auth"] != f"Bearer {BEARER}":
            return 401, {"error": "unauthorized"}
        name, args = msg["params"]["name"], msg["params"]["arguments"]
        if self.mode == "masked" and name == "coord_get_answer":
            result = {"content": [{"type": "text", "text": "masked"}], "isError": True,
                      "structuredContent": {"error": ratified.NOT_SERVED, "tool": name}}
        elif name == "coord_get_prompt_document":
            key = f"{args['kind']}/{args['name']}"
            version = ratified.SET_2026_12_07[key][0]
            result = {"isError": False, "content": [],
                      "structuredContent": {"document": {"current_version": version, "body": key}}}
        else:
            answer = {"status": "pending"}
            if self.mode == "answered":
                answer = {"status": "answered", "response": "A", "answered_by": "op@example.com",
                          "actor_class": "human"}
            result = {"isError": False, "content": [], "structuredContent": answer}
        return 200, {"jsonrpc": "2.0", "id": msg["id"], "result": result}

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def coord():
    stubs = []

    def make(mode="ok"):
        stubs.append(StubCoord(mode))
        return stubs[-1]
    yield make
    for s in stubs:
        s.close()


def has_mcp_json_above(d):
    return any(Path(x, ".mcp.json").exists() for x in [d, *d.parents])


def mcp_free_dir(tmp_path):
    """A working directory with no .mcp.json at or above it.

    tmp_path is used when it qualifies (CI). On a developer box whose TMPDIR
    sits under a home or workspace that holds a .mcp.json, a fresh directory is
    made under the first system temp root that qualifies; with none, the test
    is skipped rather than failed, because the precondition is the box's, not
    the code's."""
    if not has_mcp_json_above(tmp_path):
        cwd = tmp_path / "nowhere"
        cwd.mkdir()
        return cwd
    for root in (Path("/tmp"), Path("/var/tmp")):
        if root.is_dir() and not has_mcp_json_above(root):
            return Path(tempfile.mkdtemp(prefix="pins-nowhere-", dir=root))
    pytest.skip("no temp root on this box is free of a .mcp.json above it")


def run_live(tmp_path, *extra, bearer=BEARER):
    """`python -m pins.ratified --live` from a directory with no .mcp.json at or above it."""
    cwd = mcp_free_dir(tmp_path)
    status = tmp_path / "STATUS.md"
    status.write_text("registration: x\n")
    hdr = tmp_path / "bearer.hdr"
    hdr.write_text(f"Authorization: Bearer {bearer}\n")
    hdr.chmod(0o600)
    out = tmp_path / "pins.json"
    argv = [sys.executable, "-m", "pins.ratified", "--live", "--status", str(status), "--out", str(out), *extra]
    argv = [a.replace("{hdr}", str(hdr)) for a in argv]
    env = dict(os.environ, PYTHONPATH=str(ROOT))
    try:
        p = subprocess.run(argv, cwd=cwd, env=env, capture_output=True, text=True, timeout=120)
        assert not has_mcp_json_above(cwd)
    finally:
        if cwd != tmp_path / "nowhere":
            shutil.rmtree(cwd, ignore_errors=True)
    return p, (json.loads(out.read_text()) if out.exists() else None), out


def test_live_reads_go_to_the_door_passed_in_whatever_the_cwd(tmp_path, coord):
    c = coord()
    p, pins, out = run_live(tmp_path, "--coord", c.url, "--ctc-state", "proven", "--owner-tenant", TENANT,
                            "--bearer-file", "{hdr}")
    assert p.returncode == 0, p.stderr
    assert pins["state"] == ratified.IN_SESSION and pins["drift"] == 0
    assert pins["owner_tenant"] == TENANT
    assert pins["door"]["answered"] is True and pins["door"]["reads_answered"] == 5
    assert {r["path"] for r in c.requests} == {"/mcp"}
    assert all(r["msg"]["method"] == "tools/call" for r in c.requests)
    assert "NO DOOR ANSWERED" not in p.stdout
    for text in (p.stdout, p.stderr, out.read_text()):
        assert BEARER not in text
    # An answer's actor class reaches the verdict through the same door.
    second = tmp_path / "second"
    second.mkdir()
    p, pins, _ = run_live(second, "--coord", coord("answered").url, "--ctc-state", "proven",
                          "--owner-tenant", TENANT, "--bearer-file", "{hdr}")
    assert p.returncode == 0, p.stderr
    assert pins["state"] == ratified.PROVEN


def test_a_run_no_door_answered_says_so_distinctly(tmp_path, coord):
    c = coord("down")
    p, pins, out = run_live(tmp_path, "--coord", c.url, "--ctc-state", "proven", "--owner-tenant", TENANT,
                            "--bearer-file", "{hdr}")
    assert p.returncode == 0
    assert "NO DOOR ANSWERED" in p.stdout and "HTTP 503" in p.stdout
    assert pins["state"] == ratified.UNKNOWN and pins["drift"] is None
    assert pins["door"]["answered"] is False and "HTTP 503" in pins["door"]["reason"]
    assert pins["reasons"][0].startswith("no door answered")
    assert BEARER not in out.read_text()


def test_an_unproven_owner_sends_nothing(tmp_path, coord):
    c = coord()
    p, pins, _ = run_live(tmp_path, "--coord", c.url, "--ctc-state", "refuted", "--ctc-note", "404 for every binding")
    assert p.returncode == 0 and c.requests == []
    assert "NO DOOR ANSWERED" in p.stdout
    assert pins["door"]["answered"] is False and "CTC_STATE=refuted: 404 for every binding" in pins["door"]["reason"]
    assert pins["state"] == ratified.UNKNOWN and pins["owner_tenant"] is None
    # the same fields as a door that sent reads, so a reader of pins.json need not tell the two apart
    assert set(pins["door"]) == set(ratified.McpDoor(c.url, BEARER, TENANT).report())


def test_a_bearer_for_another_tenant_sends_nothing(tmp_path, coord):
    c = coord()
    other = jwt(tenant_id="11111111-1111-4111-8111-111111111111")
    p, pins, _ = run_live(tmp_path, "--coord", c.url, "--ctc-state", "proven", "--owner-tenant", TENANT,
                          "--bearer-file", "{hdr}", bearer=other)
    assert c.requests == [] and pins["door"]["answered"] is False
    assert "not the owner tenant" in pins["door"]["reason"]


def test_a_coord_base_that_is_neither_https_nor_loopback_is_refused(tmp_path):
    p, pins, _ = run_live(tmp_path, "--coord", "http://coord.example.com", "--ctc-state", "proven",
                          "--owner-tenant", TENANT, "--bearer-file", "{hdr}")
    assert p.returncode == 2 and pins is None and "neither https nor loopback" in p.stderr


def test_standalone_resolves_the_owner_from_the_ctc_lib_passed_in(tmp_path, coord):
    c = coord()
    lib = tmp_path / "ctc.sh"
    # A stand-in for coord-tenant-credential.sh: the same contract (CTC_TMP, CTC_COORD_URL in;
    # CTC_STATE/CTC_TENANT/CTC_NOTE out, the bearer at $CTC_TMP/bearer.hdr on proven).
    lib.write_text(
        'ctc_owner_tenant() {\n'
        f'  [ "$1" = qontinui/qontinui-dev-notes ] && [ "$CTC_COORD_URL" = "{c.url}" ] || return 0\n'
        f'  ( umask 077; printf "Authorization: Bearer %s\\n" "{BEARER}" > "$CTC_TMP/bearer.hdr" )\n'
        f'  CTC_STATE=proven; CTC_TENANT={TENANT}; CTC_NOTE="proven: stub"\n'
        '}\n')
    p, pins, _ = run_live(tmp_path, "--coord", c.url, "--ctc-lib", str(lib))
    assert p.returncode == 0, p.stderr
    assert pins["state"] == ratified.IN_SESSION and pins["owner_tenant"] == TENANT
    assert pins["door"]["answered"] is True and BEARER not in p.stdout


def test_a_read_mcp_does_not_serve_falls_back_and_exit_8_is_unknown(tmp_path, coord):
    c = coord("masked")
    revive = tmp_path / "coord-revive.sh"
    revive.write_text('echo "coord-revive: call -> TENANT_MISMATCH (acting x)" >&2\nexit 8\n')
    p, pins, _ = run_live(tmp_path, "--coord", c.url, "--ctc-state", "proven", "--owner-tenant", TENANT,
                          "--bearer-file", "{hdr}", "--coord-revive", str(revive))
    assert pins["state"] == ratified.UNKNOWN
    assert pins["door"]["fallback_reads"] == 1 and pins["door"]["answered"] is True
    assert any("exit 8" in f and "TENANT_MISMATCH" in f for f in pins["door"]["failures"])
    revive.write_text('printf \'{"isError":false,"structuredContent":{"status":"pending"}}\'\n')
    second = tmp_path / "second"
    second.mkdir()
    p, pins, _ = run_live(second, "--coord", c.url, "--ctc-state", "proven", "--owner-tenant", TENANT,
                          "--bearer-file", "{hdr}", "--coord-revive", str(revive))
    assert pins["state"] == ratified.IN_SESSION and pins["door"]["fallback_reads"] == 1


def test_live_flags_are_checked():
    with pytest.raises(SystemExit):
        ratified.main(["--live", "--status", "s", "--out", "o"])  # neither --ctc-state nor --ctc-lib
    with pytest.raises(SystemExit):
        ratified.main(["--live", "--status", "s", "--out", "o", "--ctc-state", "proven"])  # no bearer, no tenant


class Recorder:
    """A loopback HTTP server that records each request line it is sent and answers 200."""

    def __init__(self):
        self.lines = []
        rec = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _answer(self):
                rec.lines.append((self.command, self.path, self.headers.get("Authorization")))
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")

            do_GET = do_POST = _answer

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.mark.parametrize("module", ["pins.ratified", "horizon.publish", "weekly.run"])
def test_bearer_openers_ignore_the_environment_proxy(module):
    """A loopback-http door with an Authorization header must not be sent to an http_proxy (cleartext)."""
    target, proxy = Recorder(), Recorder()
    try:
        code = ("import importlib, sys, urllib.request\n"
                f"m = importlib.import_module({module!r})\n"
                "req = urllib.request.Request(sys.argv[1] + '/mcp', data=b'{}', method='POST',\n"
                "                             headers={'Authorization': 'Bearer secret-token'})\n"
                "m._OPENER.open(req, timeout=20).read()\n")
        env = {k: v for k, v in os.environ.items() if k.lower() not in ("http_proxy", "https_proxy", "no_proxy",
                                                                          "all_proxy")}
        env.update(http_proxy=proxy.url, HTTP_PROXY=proxy.url, PYTHONPATH=str(ROOT))
        p = subprocess.run([sys.executable, "-c", code, target.url], cwd=ROOT, env=env, capture_output=True,
                           text=True, timeout=60)
        assert p.returncode == 0, p.stderr
        assert proxy.lines == [], "the bearer went to the proxy"
        assert target.lines == [("POST", "/mcp", "Bearer secret-token")]
    finally:
        target.close()
        proxy.close()


def test_a_fallback_reply_that_is_not_an_object_is_unknown(tmp_path):
    revive = tmp_path / "coord-revive.sh"
    door = ratified.McpDoor("http://127.0.0.1:9", BEARER, TENANT, coord_revive=str(revive))
    for printed in ("[1, 2]", '"text"', "null", "3"):
        revive.write_text(f"printf '%s' '{printed}'\n")
        assert door._fallback("coord_get_answer", {}) == (None, False)
    assert len(door.failures) == 4 and door.answered == 0
    assert all("not an object" in f for f in door.failures)


@pytest.mark.parametrize("refusals, reads, retries", [(1, {"ok": 1}, 1), (3, None, 2)])
def test_a_retryable_refusal_is_asked_again(monkeypatch, refusals, reads, retries):
    # the refusal is longer than the 200 characters a failure line keeps: the flag is read from all of it
    refused = {"isError": True, "content": [{"type": "text",
               "text": json.dumps({"reason": "x" * 300, "retryable": True})}]}
    replies = [refused] * refusals + [{"structuredContent": {"ok": 1}}]

    class Opener:
        def open(self, req, timeout):
            return io.BytesIO(json.dumps({"result": replies.pop(0)}).encode())

    monkeypatch.setattr(ratified, "_OPENER", Opener())
    monkeypatch.setattr(ratified.McpDoor, "RETRY_DELAYS", (0, 0))
    door = ratified.McpDoor("http://127.0.0.1:9", BEARER, TENANT)
    assert door.call("coord_get_answer", {}) == reads
    assert door.retries == retries and door.sent == 1
    assert len(door.failures) == (0 if reads else 1)


def test_a_refusal_that_stands_is_not_asked_again(monkeypatch):
    asked = []

    class Opener:
        def open(self, req, timeout):
            asked.append(1)
            return io.BytesIO(json.dumps({"result": {"isError": True, "content": [
                {"type": "text", "text": "no such question"}]}}).encode())

    monkeypatch.setattr(ratified, "_OPENER", Opener())
    door = ratified.McpDoor("http://127.0.0.1:9", BEARER, TENANT)
    assert door.call("coord_get_answer", {}) is None
    assert len(asked) == 1 and door.retries == 0


def test_a_retryable_refusal_through_the_fallback_is_asked_again(monkeypatch, tmp_path):
    unserved = {"isError": True, "content": [{"type": "text", "text": "unknown tool: coord_get_answer"}]}

    class Opener:
        def open(self, req, timeout):
            return io.BytesIO(json.dumps({"result": unserved}).encode())

    refused = json.dumps({"isError": True, "content": [{"type": "text", "text": '{"retryable": true}'}]})
    revive = tmp_path / "coord-revive.sh"
    revive.write_text(f"""if [ -e "$0.asked" ]; then echo '{{"structuredContent": {{"ok": 1}}}}'
else touch "$0.asked"; echo '{refused}'; fi
""")
    monkeypatch.setattr(ratified, "_OPENER", Opener())
    monkeypatch.setattr(ratified.McpDoor, "RETRY_DELAYS", (0, 0))
    door = ratified.McpDoor("http://127.0.0.1:9", BEARER, TENANT, coord_revive=str(revive))
    assert door.call("coord_get_answer", {}) == {"ok": 1}
    assert door.retries == 1 and door.failures == []
    assert door.fallback == 1
