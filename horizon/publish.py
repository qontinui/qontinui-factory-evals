"""Post a month's horizon page to the plan library, then read it back.

    python -m horizon.publish <table.md> --month YYYY-MM [--door runner|api] [--dry-run]

The page is a plan-library `investigation_report` with slug
`factory-horizon-<YYYY-MM>`. A row's identity is
`(organization, kind, slug, source_repo)`, so `SOURCE_REPO` is a constant:
a changed `source_repo` would create a second row instead of updating the
first. Every field is sent, because the write door defaults an omitted one to
empty and rewrites the stored row with it.

Doors:

* `runner` (default): `POST http://127.0.0.1:9876/plan-library/artifacts`.
  The runner attaches its own credential; the caller sends none.
* `api`: `POST https://api.qontinui.io/api/v1/plan-library` with the device
  JWT at `~/.qontinui/coord-device-jwt`, which must carry `user_id`.

Success is never read from the write's status. The page is read back with
`GET .../plan-library/{id}/export` and its `X-Content-Sha256` must equal the
sha256 of the body sent; anything else exits 1.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

SOURCE_REPO = "qontinui-dev-notes/ledgers/horizon"
KIND = "investigation_report"
INTENT_REFS = ["success_metric/autonomous-task-horizon"]
WORK_UNIT_SLUG = "2026-12-07-nothing-measures-whether-the-factory-improves-its-own-ability-to-improve"
DOORS = {
    "runner": ("http://127.0.0.1:9876/plan-library/artifacts", "http://127.0.0.1:9876/plan-library/artifacts/{id}/export"),
    "api": ("https://api.qontinui.io/api/v1/plan-library", "https://api.qontinui.io/api/v1/plan-library/{id}/export"),
}


def payload(body: str, month: str) -> dict:
    if not re.fullmatch(r"\d{4}-\d{2}", month):
        raise ValueError(f"month {month!r} is not YYYY-MM")
    return {
        "kind": KIND, "slug": f"factory-horizon-{month}", "source_repo": SOURCE_REPO,
        "title": f"Factory horizon — {month}", "status": "published", "body": body,
        "content_sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
        "work_unit_slug": WORK_UNIT_SLUG, "intent_refs": INTENT_REFS,
        "repos": ["qontinui/qontinui-factory-evals", "qontinui/qontinui-dev-notes"],
    }


def _headers(door: str) -> dict:
    h = {"Content-Type": "application/json"}
    if door == "api":
        token = (Path.home() / ".qontinui" / "coord-device-jwt").read_text().strip()
        h["Authorization"] = f"Bearer {token}"
    return h


def post(door: str, body: dict) -> str:
    url, _ = DOORS[door]
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=_headers(door), method="POST")
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read())
    data = data.get("data", data)  # the runner wraps its answers in an ApiResponse envelope
    return str(data["id"])


def read_back(door: str, artifact_id: str) -> str | None:
    _, url = DOORS[door]
    req = urllib.request.Request(url.format(id=artifact_id), headers=_headers(door))
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.headers.get("X-Content-Sha256")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("table_md", type=Path)
    ap.add_argument("--month", required=True)
    ap.add_argument("--door", choices=sorted(DOORS), default="runner")
    ap.add_argument("--dry-run", action="store_true", help="print the payload and send nothing")
    args = ap.parse_args(argv)
    body = payload(args.table_md.read_text(encoding="utf-8"), args.month)
    if args.dry_run:
        print(json.dumps({k: v for k, v in body.items() if k != "body"}, indent=1))
        return 0
    try:
        artifact_id = post(args.door, body)
        served = read_back(args.door, artifact_id)
    except (urllib.error.URLError, KeyError, ValueError, OSError) as exc:
        print(f"publish: UNKNOWN — {exc}", file=sys.stderr)
        return 1
    if served != body["content_sha256"]:
        print(f"publish: read-back sha256 {served} differs from the body sent {body['content_sha256']}",
              file=sys.stderr)
        return 1
    print(f"PUBLISHED {artifact_id} {body['slug']} sha256={served}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
