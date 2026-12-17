"""The agent container's only way out: an HTTP CONNECT proxy to the model endpoint (plan Phase 11).

The plan's task container has "no network except the model endpoint". The
agent container sits on a docker network created with `--internal`, which has
no route out; the one other member of that network is this proxy, which is
also on an ordinary network. The agent reaches the model through
`HTTPS_PROXY=http://<proxy>:<port>`, and the proxy opens a tunnel only to a
`host:port` on its allowlist (the model endpoint, `api.anthropic.com:443` by
default). Everything else is refused and logged:

- any method other than CONNECT (plain HTTP is never forwarded);
- a CONNECT to a target not exactly on the allowlist (host compared
  case-insensitively, port exactly; no wildcard, no IP literal unless listed);
- a malformed or oversized request head.

Every decision is a JSON line on the log (stderr, or `--log`): time, client,
method, target, and `allowed` or the refusal reason, so the run publishes
every refused request beside its results. TLS stays end to end: the proxy
never sees the plaintext.

    python -m replay.egress --listen 0.0.0.0:3128 --allow api.anthropic.com:443 [--log <file>]

`network_commands()` and `agent_network_args()` give the docker commands that
build the topology; replay/run.py runs them. The agent's container is given a
resolver that does not exist (`--dns=DEAD_DNS`, an address of TEST-NET-1,
RFC 5737, which routes nowhere), so a name lookup from it cannot leave as a DNS
query either: the proxy resolves the one allowed host itself. Docker's
security advisory for CVE-2024-29018 (moby; a container on an `--internal`
network could resolve external names through the daemon's embedded DNS) lists
it fixed in 26.0.0, 25.0.5 and 23.0.11. `check_engine`
refuses any engine older than 26 (`MIN_ENGINE_MAJOR`), so the run keeps one
floor rather than tracking the backported patch releases, and the run records
the version it read.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

DEFAULT_ALLOW = ("api.anthropic.com:443",)
# A resolver address that answers nothing (TEST-NET-1, RFC 5737).
DEAD_DNS = "192.0.2.1"
MIN_ENGINE_MAJOR = 26
MAX_HEAD = 16384
HEAD_TIMEOUT = 30


def parse_target(target: str) -> tuple[str, int] | None:
    """`host:port` (or `[v6]:port`) to (lowercased host, port); None when malformed."""
    if target.startswith("["):
        host, sep, rest = target[1:].partition("]")
        if not sep or not rest.startswith(":"):
            return None
        port = rest[1:]
    else:
        host, sep, port = target.rpartition(":")
        if not sep:
            return None
    if not host or not port.isdigit() or not 0 < int(port) < 65536:
        return None
    return host.lower().rstrip("."), int(port)


class EgressProxy:
    """The allowlisting CONNECT proxy. `allow` is an iterable of `host:port`."""

    def __init__(self, allow=DEFAULT_ALLOW, log=None, connect=asyncio.open_connection):
        parsed = [parse_target(a) for a in allow]
        if any(p is None for p in parsed):
            raise ValueError(f"malformed allowlist entry in {list(allow)}")
        self.allow = frozenset(parsed)
        self.log_stream = log or sys.stderr
        self.connect = connect
        self.decisions: list[dict] = []

    def log(self, **record) -> None:
        record = {"time": round(time.time(), 3), **record}
        self.decisions.append(record)
        self.log_stream.write(json.dumps(record, sort_keys=True) + "\n")
        self.log_stream.flush()

    def decide(self, method: str, target: str) -> str | None:
        """None when the request is allowed, else the refusal reason."""
        if method != "CONNECT":
            return "method_not_connect"
        parsed = parse_target(target)
        if parsed is None:
            return "malformed_target"
        if parsed not in self.allow:
            return "target_not_allowed"
        return None

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        peer = writer.get_extra_info("peername")
        client = f"{peer[0]}:{peer[1]}" if peer else "?"
        try:
            try:
                head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), HEAD_TIMEOUT)
            except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError):
                self.log(client=client, method=None, target=None, decision="refused", reason="malformed_head")
                await self._reply(writer, 400, "Bad Request")
                return
            line = head.split(b"\r\n", 1)[0].decode("latin-1")
            parts = line.split(" ")
            method, target = (parts[0], parts[1]) if len(parts) == 3 else (line[:32], "")
            reason = self.decide(method, target) if len(parts) == 3 else "malformed_request_line"
            if reason:
                self.log(client=client, method=method, target=target, decision="refused", reason=reason)
                await self._reply(writer, 405 if reason == "method_not_connect" else 403, "Forbidden")
                return
            host, port = parse_target(target)
            try:
                up_reader, up_writer = await asyncio.wait_for(self.connect(host, port), HEAD_TIMEOUT)
            except (OSError, asyncio.TimeoutError) as exc:
                self.log(client=client, method=method, target=target, decision="failed", reason=str(exc)[:200])
                await self._reply(writer, 502, "Bad Gateway")
                return
            self.log(client=client, method=method, target=target, decision="allowed")
            writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await writer.drain()
            await asyncio.gather(self._pipe(reader, up_writer), self._pipe(up_reader, writer))
        finally:
            writer.close()

    @staticmethod
    async def _reply(writer: asyncio.StreamWriter, code: int, text: str) -> None:
        writer.write(f"HTTP/1.1 {code} {text}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode())
        try:
            await writer.drain()
        except ConnectionError:
            pass

    @staticmethod
    async def _pipe(src: asyncio.StreamReader, dst: asyncio.StreamWriter) -> None:
        try:
            while data := await src.read(65536):
                dst.write(data)
                await dst.drain()
        except (ConnectionError, asyncio.CancelledError):
            pass
        finally:
            try:
                dst.close()
            except Exception:
                pass

    async def start(self, host: str, port: int) -> asyncio.base_events.Server:
        return await asyncio.start_server(self.handle, host, port, limit=MAX_HEAD)


def network_commands(internal: str, proxy_container: str, image: str, allow=DEFAULT_ALLOW,
                     port: int = 3128, docker: str = "docker") -> list[list[str]]:
    """The docker commands that build the topology: an `--internal` network for the agent,
    and the proxy container attached to it and to the default bridge, so the proxy is the
    agent's only route out. The proxy is this file (standard library only), mounted read-only
    from the evaluator commit into the pinned image and run with `python3 -I`."""
    allow_args = [a for t in allow for a in ("--allow", t)]
    script = Path(__file__).resolve()
    return [
        [docker, "network", "create", "--internal", internal],
        [docker, "run", "--detach", "--rm", f"--name={proxy_container}", "--network=bridge", "--cap-drop=ALL",
         "--security-opt=no-new-privileges", f"--volume={script}:/opt/replay-egress.py:ro", image,
         "python3", "-I", "/opt/replay-egress.py",
         "--listen", f"0.0.0.0:{port}", *allow_args],
        [docker, "network", "connect", internal, proxy_container],
    ]


def agent_network_args(internal: str, proxy_container: str, port: int = 3128) -> list[str]:
    """`docker run` arguments that put the agent on the internal network behind the proxy, with a
    resolver that answers nothing (module doc)."""
    url = f"http://{proxy_container}:{port}"
    return [f"--network={internal}", f"--dns={DEAD_DNS}", f"--env=HTTPS_PROXY={url}", f"--env=https_proxy={url}",
            f"--env=HTTP_PROXY={url}", f"--env=http_proxy={url}", "--env=NO_PROXY=", "--env=no_proxy="]


class EngineRefused(RuntimeError):
    """The docker engine is too old, or its version cannot be read."""


def engine_version(docker: str = "docker", run=None) -> str:
    """The docker server's version string (`docker version --format {{.Server.Version}}`)."""
    import subprocess
    run = run or subprocess.run
    proc = run([docker, "version", "--format", "{{.Server.Version}}"], capture_output=True, text=True)
    version = (proc.stdout or "").strip()
    if proc.returncode != 0 or not version:
        raise EngineRefused(f"the docker engine's version could not be read: {(proc.stderr or '').strip()[:300]}")
    return version


def check_engine(version: str) -> str:
    """`version` when its major is at least MIN_ENGINE_MAJOR, else EngineRefused (module doc)."""
    head = version.split(".", 1)[0]
    if not head.isdigit():
        raise EngineRefused(f"docker engine version {version!r} is not readable as a number")
    if int(head) < MIN_ENGINE_MAJOR:
        raise EngineRefused(f"docker engine {version} is older than {MIN_ENGINE_MAJOR}.0: its internal networks "
                            "could resolve external names before the CVE-2024-29018 fix, and this run keeps one floor of 26.0")
    return version


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m replay.egress", description=__doc__.split("\n\n")[0])
    ap.add_argument("--listen", default="0.0.0.0:3128")
    ap.add_argument("--allow", action="append", default=None, help="host:port (repeatable)")
    ap.add_argument("--log", default=None, help="append decisions here (default stderr)")
    args = ap.parse_args(argv)
    host, port = parse_target(args.listen) or (None, None)
    if host is None:
        ap.error(f"bad --listen {args.listen}")
    log = open(args.log, "a", encoding="utf-8") if args.log else None
    proxy = EgressProxy(args.allow or DEFAULT_ALLOW, log=log)

    async def serve():
        server = await proxy.start(host, port)
        async with server:
            await server.serve_forever()

    try:
        asyncio.run(serve())
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
