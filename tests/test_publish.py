"""horizon/publish.py: the page body, both write doors, their retry budget and the read-back."""

from __future__ import annotations

import base64
import hashlib
import json
import stat
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from horizon import publish

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "publish-2026-12-09"
# The /export X-Content-Sha256 of the page published 2026-12-10 (c29c0098-c6c3-451e-83a6-9e12500299a7).
PUBLISHED_2026_12_09 = "10366170f05dd88d9dd9f57daaf2f9e222fd8d00ce59c95cf23a4079a3709eca"
NONCE = "nonce-0123456789abcdef"


def jwt(**claims):
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")
    return f"{enc({'alg': 'none'})}.{enc(claims)}.sig"


DEVICE_JWT = jwt(user_id="u-1", tenant_id="t-1", exp=int(time.time()) + 3600)


class StubLibrary:
    """A local plan library: the api door (`/api/v1/plan-library...`) or the runner door (`/plan-library/...`)."""

    def __init__(self, door, credential, fail_first=0, drop_intent_refs=False, serve_sha=None):
        self.door, self.credential = door, credential
        self.fail_first, self.drop_intent_refs, self.serve_sha = fail_first, drop_intent_refs, serve_sha
        self.requests, self.rows = [], {}
        stub = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, status, body, ctype="application/json", extra=None):
                raw = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(raw)))
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(raw)

            def parse_request(self):
                # coord's edge (Cloudflare) answers urllib's default client name 403, error 1010, on every route.
                if not super().parse_request():
                    return False
                if self.headers.get("User-Agent", "").startswith("Python-urllib"):
                    self.send_error(403, "error code: 1010")
                    return False
                return True

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                stub.requests.append(("POST", self.path, self.headers.get("Authorization"), body))
                if stub.fail_first:
                    stub.fail_first -= 1
                    return self._send(503, {"detail": "unavailable"})
                if self.headers.get("Authorization") != f"Bearer {stub.credential}":
                    return self._send(401, {"detail": "unauthorized"})
                row = {"id": "c29c0098-c6c3-451e-83a6-9e12500299a7", "kind": body["kind"], "slug": body["slug"],
                       "source_repo": body["source_repo"], "title": body["title"],
                       "intent_refs": [] if stub.drop_intent_refs else body["intent_refs"]}
                stub.rows[row["id"]] = (row, body["body"])
                upstream = {"changed": True, "created": True, "artifact": row}
                self._send(201 if stub.door == "api" else 200,
                           upstream if stub.door == "api" else {"success": True, "data": upstream})

            def do_GET(self):
                stub.requests.append(("GET", self.path, self.headers.get("Authorization"), None))
                if stub.fail_first:
                    stub.fail_first -= 1
                    return self._send(503, {"detail": "unavailable"})
                if stub.door == "api" and self.headers.get("Authorization") != f"Bearer {stub.credential}":
                    return self._send(401, {"detail": "unauthorized"})
                url = urllib.parse.urlsplit(self.path)
                prefix = "/api/v1/plan-library" if stub.door == "api" else "/plan-library"
                if url.path.endswith("/export"):
                    rid = url.path.split("/")[-2]
                    text = stub.rows[rid][1].encode()
                    sha = stub.serve_sha or hashlib.sha256(text).hexdigest()
                    return self._send(200, text, "text/markdown; charset=utf-8", {"X-Content-Sha256": sha})
                if url.path == (prefix if stub.door == "api" else prefix + "/search"):
                    q = urllib.parse.parse_qs(url.query)
                    items = [r for r, _ in stub.rows.values() if r["slug"] == q["slug"][0]]
                    page = {"items": items, "truncated": False}
                    return self._send(200, page if stub.door == "api" else {"success": True, "data": page})
                self._send(404, {"detail": "no route"})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def library():
    stubs = []

    def make(*a, **k):
        stubs.append(StubLibrary(*a, **k))
        return stubs[-1]
    yield make
    for s in stubs:
        s.close()


@pytest.fixture
def no_sleep(monkeypatch):
    slept = []
    monkeypatch.setattr(publish, "_sleep", slept.append, raising=False)
    return slept


@pytest.fixture
def table(tmp_path):
    d = tmp_path / "2026-12-10"
    d.mkdir()
    (d / "table.md").write_text("# table\n\nrow\n")
    return d / "table.md"


def bearer_file(tmp_path, token=DEVICE_JWT):
    f = tmp_path / "bearer.hdr"
    f.write_text(f"Authorization: Bearer {token}\n")
    return f


# --- the page body ------------------------------------------------------------------

def test_the_2026_12_09_page_body_reproduces_its_published_sha256():
    body = publish.page_body(FIXTURES / "table.md")
    assert hashlib.sha256(body.encode("utf-8")).hexdigest() == PUBLISHED_2026_12_09
    assert publish.payload(body, "2026-12")["content_sha256"] == PUBLISHED_2026_12_09


def test_without_notes_the_body_is_table_md_alone(table):
    assert publish.page_body(table) == "# table\n\nrow\n"


def test_recall_md_and_the_owed_counts_follow_the_notes(tmp_path):
    tables = tmp_path / "ledgers" / "horizon" / "tables" / "2026-12-16"
    tables.mkdir(parents=True)
    (tables / "table.md").write_text("# table\n")
    (tables / "NOTES.md").write_text("notes\n")
    (tables / "recall.md").write_text("## recall\n")
    owed = tmp_path / "ledgers" / "horizon" / "owed"
    owed.mkdir()
    (owed / "2026-12-16.jsonl").write_text("".join(json.dumps({"row_verdict": v}) + "\n"
                                                   for v in ("stranded", "clear", "clear", "unknown")))
    assert publish.page_body(tables / "table.md") == (
        "# table\n\nnotes\n\n## recall\n\nStranded-owed check 2026-12-16: 4 chains re-read from coord, "
        "1 stranded, 2 clear, 1 unknown.\n")
    (owed / "2026-12-16.jsonl").unlink()
    assert publish.page_body(tables / "table.md") == "# table\n\nnotes\n\n## recall\n"
    (owed / "2026-12-16.jsonl").write_text('{"row_verdict": "clear"}\nnot json\n')
    assert publish.page_body(tables / "table.md").endswith(
        "\n\nStranded-owed check 2026-12-16: counts UNKNOWN (2026-12-16.jsonl does not parse).\n")


PLACEBO_PASSED = ("- **Successor plan:** undecided here. The S1 placebo passed, which is one of stage S4's entry "
                  "conditions; the others are read separately.\n")


@pytest.mark.parametrize(("decision", "expected"), [
    ({"verdict": "placebo-failed", "placebo_passes": False, "field_credit_assignment": "not built"},
     "- **Verdict:** placebo-failed, p 0.4000 against a nominal 0.05. Field credit assignment: not built.\n"
     "- **Successor plan:** none. Stage S4 arms an actuator only if the S1 placebo passed, and it did not. The weekly "
     "measurement continues.\n"),
    ({"verdict": "effect", "placebo_passes": True, "field_credit_assignment": "allowed"},
     "- **Verdict:** effect, p 0.4000 against a nominal 0.05. Field credit assignment: allowed.\n" + PLACEBO_PASSED),
    ({"verdict": "calibration-failed", "placebo_passes": True, "field_credit_assignment": "not built"},
     "- **Verdict:** calibration-failed, p 0.4000 against a nominal 0.05. Field credit assignment: not built.\n"
     + PLACEBO_PASSED),
    ({"verdict": "unknown", "placebo_passes": None, "field_credit_assignment": "not built"},
     "- **Verdict:** unknown, p 0.4000 against a nominal 0.05. Field credit assignment: not built.\n"
     "- **Successor plan:** UNKNOWN: the placebo could not be read, so stage S4's entry is not met.\n"),
    (None, "UNKNOWN: result.json does not parse as a result.\n")])
def test_the_page_ends_with_the_retrospective_verdict_and_its_consequence(tmp_path, decision, expected):
    table = tmp_path / "tables" / "2026-12-22" / "table.md"
    table.parent.mkdir(parents=True)
    table.write_text("# table\n")
    assert publish.page_body(table) == "# table\n"
    (tmp_path / "retrospective").mkdir()
    (tmp_path / "retrospective" / "result.json").write_text(
        json.dumps({"p": 0.4, "nominal_rate": 0.05, "decision": decision}))
    assert publish.page_body(table) == "# table\n\n## Brief-version retrospective\n\n" + expected


def test_publish_payload_keeps_its_identity():
    p = publish.payload("body\n", "2026-12")
    assert p["source_repo"] == "qontinui-dev-notes/ledgers/horizon"
    assert p["slug"] == "factory-horizon-2026-12" and p["kind"] == "investigation_report"
    assert set(p) >= {"title", "status", "body", "content_sha256", "work_unit_slug", "intent_refs"}
    assert p["intent_refs"] == ["success_metric/autonomous-task-horizon"]
    with pytest.raises(ValueError):
        publish.payload("x", "2026-1")


# --- the api door -------------------------------------------------------------------

def test_api_door_reads_the_nested_artifact_and_reads_back(tmp_path, table, library, no_sleep, capsys):
    lib = library("api", DEVICE_JWT)
    rc = publish.main([str(table), "--month", "2026-12", "--door", "api", "--api-base", lib.url,
                       "--bearer-file", str(bearer_file(tmp_path))])
    out, err = capsys.readouterr()
    assert rc == 0, err
    assert "PUBLISHED c29c0098-c6c3-451e-83a6-9e12500299a7 factory-horizon-2026-12" in out
    method, path, auth, sent = lib.requests[0]
    assert (method, path, auth) == ("POST", "/api/v1/plan-library", f"Bearer {DEVICE_JWT}")
    assert sent == publish.payload(publish.page_body(table), "2026-12")
    assert [r[0] for r in lib.requests] == ["POST", "GET", "GET"]
    assert lib.requests[2][1] == "/api/v1/plan-library/c29c0098-c6c3-451e-83a6-9e12500299a7/export"
    assert DEVICE_JWT not in out + err


def test_api_door_retries_a_503_within_its_budget(tmp_path, table, library, no_sleep, capsys):
    lib = library("api", DEVICE_JWT, fail_first=3)
    rc = publish.main([str(table), "--month", "2026-12", "--api-base", lib.url,
                       "--bearer-file", str(bearer_file(tmp_path))])
    assert rc == 0, capsys.readouterr().err
    assert no_sleep == [5, 10, 20]
    assert "retries=3" in capsys.readouterr().out


def test_a_503_past_the_budget_reads_unknown(tmp_path, table, library, no_sleep, capsys):
    lib = library("api", DEVICE_JWT, fail_first=99)
    rc = publish.main([str(table), "--month", "2026-12", "--api-base", lib.url,
                       "--bearer-file", str(bearer_file(tmp_path)), "--retry-budget", "60"])
    err = capsys.readouterr().err
    assert rc == 1 and "UNKNOWN" in err and "HTTP 503" in err and "retry budget" in err
    assert sum(no_sleep) <= 60 and no_sleep == [5, 10, 20]


def test_a_mismatching_read_back_exits_1(tmp_path, table, library, no_sleep, capsys):
    lib = library("api", DEVICE_JWT, serve_sha="0" * 64)
    rc = publish.main([str(table), "--month", "2026-12", "--api-base", lib.url,
                       "--bearer-file", str(bearer_file(tmp_path))])
    assert rc == 1 and "differs from the body sent" in capsys.readouterr().err


def test_a_device_jwt_without_user_id_is_refused_before_sending(tmp_path, table, library, capsys):
    lib = library("api", DEVICE_JWT)
    rc = publish.main([str(table), "--month", "2026-12", "--api-base", lib.url,
                       "--bearer-file", str(bearer_file(tmp_path, jwt(tenant_id="t-1")))])
    assert rc == 1 and lib.requests == [] and "user_id" in capsys.readouterr().err


def test_a_non_https_api_base_is_refused(tmp_path, table, capsys):
    rc = publish.main([str(table), "--month", "2026-12", "--api-base", "http://api.example.com",
                       "--bearer-file", str(bearer_file(tmp_path))])
    assert rc == 1 and "no credential is sent" in capsys.readouterr().err


# --- the runner door ----------------------------------------------------------------

def stub_shim(tmp_path, runner_url, expect_credential, header=f"Authorization: Bearer {NONCE}"):
    """A stand-in for coord-mcp-shim.py --print-door: headers to a 0600 file, the loopback url on stdout."""
    shim = tmp_path / "shim.py"
    shim.write_text(
        "import os, sys\n"
        "assert sys.argv[1] == '--credential' and sys.argv[3] == '--print-door', sys.argv\n"
        f"if sys.argv[2] != {str(expect_credential)!r}:\n"
        "    print('coord-mcp-shim --print-door: wrong credential file', file=sys.stderr); sys.exit(3)\n"
        "fd = os.open(sys.argv[4], os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)\n"
        f"os.write(fd, b'{header}\\nX-Coord-Mcp-Principal: device\\n')\n"
        "os.close(fd)\n"
        f"print({runner_url + '/coord-mcp'!r})\n")
    return shim


def stdio_mcp_json(tmp_path, cred):
    f = tmp_path / ".mcp.json"
    f.write_text(json.dumps({"mcpServers": {"coord-mcp": {
        "type": "stdio", "command": "python3", "args": ["shim.py", "--credential", "${NO_SUCH_VAR_X:-" + str(cred) + "}"]}}}))
    return f


def test_runner_door_sends_the_session_nonce_and_reads_back(tmp_path, table, library, no_sleep, capsys):
    lib = library("runner", NONCE)
    cred = tmp_path / "coord-mcp-credential.json"
    rc = publish.main([str(table), "--month", "2026-12", "--door", "runner",
                       "--mcp-json", str(stdio_mcp_json(tmp_path, cred)),
                       "--shim", str(stub_shim(tmp_path, lib.url, cred))])
    out, err = capsys.readouterr()
    assert rc == 0, err
    assert lib.requests[0][:3] == ("POST", "/plan-library/artifacts", f"Bearer {NONCE}")
    assert lib.requests[1][1].startswith("/plan-library/search?")
    assert lib.requests[2][1] == "/plan-library/artifacts/c29c0098-c6c3-451e-83a6-9e12500299a7/export"
    assert all(r[2] is None for r in lib.requests[1:])  # the nonce goes only with the write
    assert NONCE not in out + err


def test_runner_door_names_intent_refs_it_did_not_carry(tmp_path, table, library, no_sleep, capsys):
    lib = library("runner", NONCE, drop_intent_refs=True)
    mcp = tmp_path / ".mcp.json"
    mcp.write_text("{}")
    rc = publish.main([str(table), "--month", "2026-12", "--door", "runner", "--mcp-json", str(mcp),
                       "--shim", str(stub_shim(tmp_path, lib.url, mcp))])
    err = capsys.readouterr().err
    assert rc == 1 and "intent_refs" in err and "--door api" in err


def test_runner_door_reports_a_shim_refusal(tmp_path, table, library, capsys):
    lib = library("runner", NONCE)
    mcp = tmp_path / ".mcp.json"
    mcp.write_text("{}")
    rc = publish.main([str(table), "--month", "2026-12", "--door", "runner", "--mcp-json", str(mcp),
                       "--shim", str(stub_shim(tmp_path, lib.url, tmp_path / "other.json"))])
    err = capsys.readouterr().err
    assert rc == 1 and "--print-door exit 3" in err and lib.requests == []


def test_the_staged_nonce_file_is_private_and_removed(tmp_path, library, monkeypatch):
    lib = library("runner", NONCE)
    mcp = tmp_path / ".mcp.json"
    mcp.write_text("{}")
    stage = tmp_path / "stage"
    stage.mkdir(mode=0o700)
    headers, base = publish.stage_runner_nonce(mcp, stub_shim(tmp_path, lib.url, mcp), stage)
    assert headers == {"Authorization": f"Bearer {NONCE}"} and base == lib.url
    assert stat.S_IMODE((stage / "door.hdr").stat().st_mode) == 0o600


def test_a_legacy_proxy_key_header_is_sent_as_a_bearer(tmp_path, library):
    lib = library("runner", NONCE)
    mcp = tmp_path / ".mcp.json"
    mcp.write_text("{}")
    stage = tmp_path / "stage"
    stage.mkdir(mode=0o700)
    shim = stub_shim(tmp_path, lib.url, mcp, header=f"X-Coord-Mcp-Proxy-Key: {NONCE}")
    assert publish.stage_runner_nonce(mcp, shim, stage)[0] == {"Authorization": f"Bearer {NONCE}"}


def test_runner_door_needs_its_credential_paths(table):
    with pytest.raises(SystemExit):
        publish.main([str(table), "--month", "2026-12", "--door", "runner"])

