"""weekly/snapshot.py's plan Phase 3b additions, and how horizon/compute.py reads them.

The queue and edges sources (each UNKNOWN, never empty, when it cannot be read whole), the S0 and state machinery
that counts them, the procedure provenance take refuses without and verify reads, and section 6.2's completion,
requested-first draw and section 6.1's successor as compute.py reads them from a schema-9 snapshot. Everything is
synthetic and offline: no request leaves the process.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import threading
from pathlib import Path

import pytest

import test_horizon as th
from horizon import compute

REPO = Path(__file__).resolve().parent.parent
PROCEDURE = REPO / "weekly" / "snapshot.py"

_spec = importlib.util.spec_from_file_location("weekly_snapshot", PROCEDURE)
snap = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(snap)

UNIT_A = "00000000-0000-4000-8000-00000000000a"
UNIT_B = "00000000-0000-4000-8000-00000000000b"
ART_A = "10000000-0000-4000-8000-00000000000a"
ART_B = "10000000-0000-4000-8000-00000000000b"


# --- the queue source ------------------------------------------------------------------

class FakeCoord:
    """A coord answering each path from a table; a path it does not hold answers 404."""

    def __init__(self, answers: dict):
        self.answers = answers
        self.asked: list[tuple[str, dict]] = []
        self.requests = self.retries = 0

    def get(self, path, params=None, door=None, final=None):
        self.asked.append((path, dict(params or {})))
        answer = self.answers.get(path)
        if callable(answer):
            return answer(dict(params or {}))
        return answer if answer is not None else (404, {"error": f"unexpected {path}"})

    def reset_breaker(self, door):
        pass


def queue_doc(**over):
    item = {"work_unit_id": UNIT_A, "slug": "a", "first_ever_shipped_at": "2026-12-01T00:00:00Z",
            "selection": "sampled", "bucket": "S", "refuted_verdict_id": None, "claim": {"slug": "a"}}
    doc = {"degraded": False, "generated_at": "2026-12-10T00:00:00Z",
           "window": {"days": 365, "from": "2025-12-10T00:00:00Z", "to": "2026-12-10T00:00:00Z"},
           "population_query_id": "q", "effective_rate_bp": 1500, "configured_rate_bp": 1000, "rate_source": "x",
           "surge_reason": None, "population": 40, "already_verdicted": 3, "selected_total": 1, "recheck_total": 0,
           "selected": [item], "recheck": [], "limit": 100, "truncated": False, "next_cursor": None,
           "walk_complete": True, "selection_digest": "d" * 64,
           "claims_unreadable": {"count": 0, "first": []}, "not_a_claim": {"count": 0, "first": []}}
    doc.update(over)
    return doc


def entry_of(src) -> dict:
    return {"state": src.state, "rows": len(src.rows), "unknown_rows": src.unknown_rows, "reasons": src.reasons,
            "path": "queue.jsonl.gz", **{f"detail_{k}": v for k, v in src.extra.items()}}


def test_whole_queue_reads_ok_with_its_recorded_fields():
    coord = FakeCoord({"/coord/verification/queue": (200, queue_doc())})
    src = snap.read_queue(coord)
    assert coord.asked == [("/coord/verification/queue", {"window": "365d", "limit": "100"})]
    assert src.state == "ok" and src.reasons == []
    assert src.rows[0]["selection"] == "sampled" and src.rows[0]["bucket"] == "S" and src.rows[0]["list"] == "selected"
    for key, value in (("effective_rate_bp", 1500), ("population", 40), ("selected_total", 1), ("limit", 100),
                       ("truncated", False)):
        assert src.extra[key] == value
    assert src.extra["window"]["from"] == "2025-12-10T00:00:00Z"
    entry = entry_of(src)
    assert snap.recount("queue", entry, src.rows) == []


def test_truncated_queue_is_unknown_and_recount_holds_it_there():
    # A last page (no next_cursor) that still says truncated: the walk is not whole.
    doc = queue_doc(selected_total=1989, truncated=True, walk_complete=None, limit=100)
    src = snap.read_queue(FakeCoord({"/coord/verification/queue": (200, doc)}))
    assert src.state == "UNKNOWN"
    assert any("truncated" in r and "requested-first" in r and "completion" in r for r in src.reasons)
    entry = entry_of(src)
    assert snap.recount("queue", entry, src.rows) == []
    # An entry rewritten to read ok beside truncated true is below the state its record forces.
    forged = {**entry, "state": "ok", "reasons": []}
    assert any("at least UNKNOWN" in p for p in snap.recount("queue", forged, src.rows))


@pytest.mark.parametrize("answer, needle", [
    ((503, {"error": "store_unavailable"}), "http 503"),
    ((200, {"degraded": True, "reason": "verification surface missing", "selected": None}), "degraded True"),
    ((200, queue_doc(claims_unreadable={"count": 2, "first": ["x"]})), "could not read 2"),
    ((200, queue_doc(selected_total=3)), "not coord's 3 + 0"),
])
def test_queue_that_cannot_be_read_whole_is_unknown_never_empty(answer, needle):
    src = snap.read_queue(FakeCoord({"/coord/verification/queue": answer}))
    assert src.state == "UNKNOWN" and any(needle in r for r in src.reasons), src.reasons


def test_not_a_claim_units_are_counted_out_of_a_whole_list():
    doc = queue_doc(selected_total=2, not_a_claim={"count": 1, "first": ["b (no_citations)"]})
    src = snap.read_queue(FakeCoord({"/coord/verification/queue": (200, doc)}))
    assert src.state == "ok", src.reasons


def paged_queue(n_selected: int, n_recheck: int = 0, limit: int = 100, *, digest_at=None, fail_at=None,
                stop_at=None, total_at=None):
    """A fake coord serving a queue of n_recheck + n_selected candidates in pages of `limit`, the way
    queue_response does: rechecks first, a next_cursor on every page but the last, one selection_digest. digest_at,
    fail_at, stop_at and total_at name a 1-based page that answers with a moved digest, an http 503, a null
    next_cursor that is not the last page, or a moved selected_total."""
    ids = [("recheck", f"00000000-0000-4000-8000-{i:012x}") for i in range(n_recheck)]
    ids += [("selected", f"00000000-0000-4000-9000-{i:012x}") for i in range(n_selected)]
    pages = [ids[i:i + limit] for i in range(0, len(ids), limit)] or [[]]

    def answer(params):
        index = int(params["cursor"].split(":")[1]) if "cursor" in params else 0
        page_no = index + 1
        if fail_at == page_no:
            return 503, {"error": "store_unavailable"}
        last = index == len(pages) - 1 or stop_at == page_no
        items = {"recheck": [], "selected": []}
        for lst, uid in pages[index]:
            items[lst].append({"work_unit_id": uid, "slug": uid[-4:], "first_ever_shipped_at": "2026-12-01T00:00:00Z",
                               "selection": "recheck" if lst == "recheck" else "sampled", "bucket": "S",
                               "refuted_verdict_id": None, "claim": {"slug": uid[-4:]}})
        doc = queue_doc(selected=items["selected"], recheck=items["recheck"], selected_total=n_selected,
                        recheck_total=n_recheck, limit=limit, truncated=not last,
                        next_cursor=None if last else f"vq:{index + 1}",
                        walk_complete=True if last and stop_at is None else None,
                        selection_digest=("e" if digest_at == page_no else "d") * 64)
        if total_at == page_no:
            doc["selected_total"] = n_selected + 1
        return 200, doc

    return FakeCoord({"/coord/verification/queue": answer})


def test_paged_queue_walks_every_page_and_reads_ok():
    coord = paged_queue(250, 3)
    src = snap.read_queue(coord)
    assert src.state == "ok", src.reasons
    assert [p.get("cursor") for _, p in coord.asked] == [None, "vq:1", "vq:2"]
    assert all(p["limit"] == "100" and p["window"] == "365d" for _, p in coord.asked)
    assert len(src.rows) == 253 and len({r["work_unit_id"] for r in src.rows}) == 253
    assert src.extra["pages"] == 3 and src.extra["walk_complete"] is True and src.extra["truncated"] is False
    assert src.extra["selection_digest"] == "d" * 64
    assert src.extra["listed_by_list"] == {"recheck": 3, "selected": 250}
    entry = entry_of(src)
    assert snap.queue_problem(entry) is None and snap.recount("queue", entry, src.rows) == []


def test_digest_change_mid_walk_is_unknown_never_partial():
    src = snap.read_queue(paged_queue(250, digest_at=2))
    assert src.state == "UNKNOWN"
    assert any("selection_digest" in r and "moved mid-walk" in r for r in src.reasons), src.reasons
    assert src.extra["walk_complete"] is False and src.extra["truncated"] is True
    entry = entry_of(src)
    assert snap.queue_problem(entry) is not None and snap.recount("queue", entry, src.rows) == []
    forged = {**entry, "state": "ok", "reasons": []}
    assert any("at least UNKNOWN" in p for p in snap.recount("queue", forged, src.rows))


SELECTION_CHANGED = (400, {"error": "selection_changed", "message": "restart the walk from page 1"})


def moving_queue(moves: int, *, on_page: int, how: str):
    """A coord whose selection moves during each of the first `moves` walks, at page `on_page`: it refuses the
    cursor with 400 selection_changed, or serves the page under another digest or selected_total. Every walk lists
    other units and a dropped walk's pages count claims, so a row or count kept from a dropped walk shows."""
    walk = {"n": 0}

    def answer(params):
        if "cursor" not in params:
            walk["n"] += 1
        page_no = int(params["cursor"].split(":")[1]) + 1 if "cursor" in params else 1
        if walk["n"] <= moves and page_no == on_page and how == "refusal":
            return SELECTION_CHANGED
        dropped = walk["n"] <= moves
        moved = {f"{how}_at": on_page} if dropped and how != "refusal" else {}
        status, doc = paged_queue(250, 3, **moved).answers["/coord/verification/queue"](params)
        if dropped:
            doc.update(claims_unreadable={"count": 2, "first": ["x"]}, not_a_claim={"count": 1, "first": ["y"]})
        for row in doc["recheck"] + doc["selected"]:
            row["work_unit_id"] = f"{walk['n']:08x}" + row["work_unit_id"][8:]
        return status, doc

    return FakeCoord({"/coord/verification/queue": answer})


@pytest.mark.parametrize("how", ["refusal", "digest", "total"])
@pytest.mark.parametrize("moves", [1, snap.QUEUE_MAX_WALKS - 1])
def test_a_selection_that_moves_restarts_the_walk_and_drops_its_rows(how, moves):
    coord = moving_queue(moves, on_page=3, how=how)
    src = snap.read_queue(coord)
    assert src.state == "ok" and src.reasons == [], src.reasons
    assert [p.get("cursor") for _, p in coord.asked] == [None, "vq:1", "vq:2"] * (moves + 1)
    assert src.extra["walks"] == moves + 1 and src.extra["pages"] == 3 and src.extra["walk_complete"] is True
    assert src.extra["claims_unreadable"] == 0 and src.extra["not_a_claim"] == 0
    # Only the last walk's rows are kept: no row of a dropped walk is joined to it.
    assert len(src.rows) == 253 and {r["work_unit_id"][:8] for r in src.rows} == {f"{moves + 1:08x}"}
    entry = entry_of(src)
    assert snap.queue_problem(entry) is None and snap.recount("queue", entry, src.rows) == []


@pytest.mark.parametrize("how, needle", [("refusal", "selection_changed"), ("digest", "moved mid-walk")])
def test_a_selection_that_moves_in_every_walk_is_unknown_after_the_bound(how, needle):
    coord = moving_queue(10 ** 6, on_page=2, how=how)
    src = snap.read_queue(coord)
    assert len(coord.asked) == 2 * snap.QUEUE_MAX_WALKS and src.extra["walks"] == snap.QUEUE_MAX_WALKS
    assert src.state == "UNKNOWN" and any(needle in r for r in src.reasons), src.reasons
    assert src.extra["walk_complete"] is False and len(src.rows) == 100
    assert snap.recount("queue", entry_of(src), src.rows) == []


def test_a_failed_first_page_after_a_restart_records_the_walk():
    inner = moving_queue(1, on_page=2, how="refusal")
    seen = {"first_pages": 0}

    def answer(params):
        seen["first_pages"] += "cursor" not in params
        if seen["first_pages"] == 2:
            return 503, {"error": "store_unavailable"}
        return inner.answers["/coord/verification/queue"](params)

    src = snap.read_queue(FakeCoord({"/coord/verification/queue": answer}))
    assert src.state == "UNKNOWN" and src.rows == [] and src.extra == {"walks": 2}
    assert any("walk 2: page 1: http 503" in r for r in src.reasons), src.reasons


def test_another_refusal_or_a_selection_changed_on_page_1_does_not_restart():
    # Page 1 sends no cursor, so there is no walk for a selection to move under: restarting it could only loop.
    coord = FakeCoord({"/coord/verification/queue": SELECTION_CHANGED})
    assert snap.read_queue(coord).state == "UNKNOWN" and len(coord.asked) == 1
    inner = paged_queue(250)
    bad = FakeCoord({"/coord/verification/queue": lambda params: (400, {"error": "bad_cursor"})
                     if "cursor" in params else inner.answers["/coord/verification/queue"](params)})
    src = snap.read_queue(bad)
    assert src.state == "UNKNOWN" and len(bad.asked) == 2 and src.extra["walks"] == 1


def test_total_change_mid_walk_is_unknown():
    src = snap.read_queue(paged_queue(250, total_at=3))
    assert src.state == "UNKNOWN" and any("selected_total" in r for r in src.reasons), src.reasons


def test_early_stop_is_unknown_never_partial():
    # coord answers a null next_cursor on page 2 of 3 without walk_complete: the walk stopped early.
    src = snap.read_queue(paged_queue(250, stop_at=2))
    assert src.state == "UNKNOWN" and src.extra["walk_complete"] is False, src.reasons
    assert any("walk_complete" in r for r in src.reasons), src.reasons


def test_failed_page_mid_walk_is_unknown_never_partial():
    src = snap.read_queue(paged_queue(250, fail_at=3))
    assert src.state == "UNKNOWN" and any("page 3: http 503" in r for r in src.reasons), src.reasons
    assert len(src.rows) == 200 and src.extra["walk_complete"] is False


def test_a_row_repeated_across_pages_is_unknown_even_when_counts_reconcile():
    # Page 2 repeats a row of page 1 and omits one: the counts still add up, the list is not whole.
    inner = paged_queue(150)
    first_page = {}

    def answer(params):
        status, doc = inner.answers["/coord/verification/queue"](params)
        if "cursor" not in params:
            first_page["row"] = doc["selected"][0]
        else:
            doc["selected"][0] = first_page["row"]
        return status, doc

    src = snap.read_queue(FakeCoord({"/coord/verification/queue": answer}))
    assert src.state == "UNKNOWN" and src.extra["walk_complete"] is False and src.extra["truncated"] is True
    assert any("more than once" in r for r in src.reasons), src.reasons
    # status and verify recompute it from the file: an entry rewritten to read ok and whole is below its floor.
    forged = {**entry_of(src), "state": "ok", "reasons": [], "detail_walk_complete": True, "detail_truncated": False}
    assert any("at least UNKNOWN" in p and "more than once" in p for p in snap.recount("queue", forged, src.rows))
    # row 1 is not the repeated one (row 0 is), so the repeat survives beside an id that is not hashable
    odd = src.rows[:1] + [{**src.rows[1], "work_unit_id": ["not", "hashable"]}] + src.rows[2:]
    floors = snap.state_floors("queue", forged, odd)  # an unhashable id reads as a floor, never raises
    assert any(f == "UNKNOWN" and "more than once" in why for f, why in floors), floors


def test_a_page_refused_mid_walk_is_not_counted():
    src = snap.read_queue(paged_queue(250, digest_at=2))
    assert src.extra["pages"] == 1 and len(src.rows) == 100
    no_digest = snap.read_queue(FakeCoord({"/coord/verification/queue": (200, queue_doc(selection_digest=None))}))
    assert no_digest.state == "UNKNOWN" and no_digest.extra["pages"] == 0 and no_digest.rows == []


def test_walk_longer_than_the_totals_allow_stops():
    loop = FakeCoord({"/coord/verification/queue": lambda params: (200, queue_doc(
        next_cursor="vq:again", walk_complete=None, truncated=True))})
    src = snap.read_queue(loop)
    assert src.state == "UNKNOWN" and len(loop.asked) == 1, (len(loop.asked), src.reasons)
    assert any("past the 1 page(s)" in r for r in src.reasons), src.reasons


def test_a_schema_9_unpaged_entry_is_judged_by_its_own_rule():
    # A horizon-snapshot/9 entry records no pages: whole only when coord answered truncated false within the limit.
    whole = {"detail_selected_total": 1, "detail_recheck_total": 0, "detail_limit": 100, "detail_truncated": False,
             "detail_claims_unreadable": 0, "detail_not_a_claim": 0, "detail_listed_by_list": {"selected": 1}}
    assert snap.queue_problem(whole) is None
    assert "did not page" in snap.queue_problem({**whole, "detail_truncated": True, "detail_selected_total": 150})


def test_compute_reads_a_schema_10_and_an_11_snapshot():
    assert {"horizon-snapshot/10", "horizon-snapshot/11"} < set(compute.PER_UNIT_EDGES_SCHEMAS)


# --- the edges source ------------------------------------------------------------------

def walked(*rows):
    return [{"id": r[0], "slug": r[1], "status": r[2]} for r in rows]


def plan_library(artifacts: dict, *, ignore_filter=False, truncated=False):
    """A plan library holding {id: artifact}; the list route filters by work_unit_slug or slug unless told not to."""
    def listing(params):
        items = list(artifacts.values())
        for key in ("work_unit_slug", "slug"):
            if key in params and not ignore_filter:
                items = [a for a in items if a.get(key) == params[key]]
        return 200, {"items": [{k: a.get(k) for k in ("id", "slug", "kind", "work_unit_slug")} for a in items],
                     "total": len(items), "truncated": truncated, "next_cursor": None}
    answers = {snap.PLAN_LIBRARY_PATH: listing}
    for aid, art in artifacts.items():
        answers[f"{snap.PLAN_LIBRARY_PATH}/{aid}"] = (200, art)
    return FakeCoord(answers)


def artifact(aid, stem, edges=()):
    return {"id": aid, "slug": stem, "kind": "plan", "work_unit_slug": stem, "source_repo": "d/plans",
            "status": "superseded", "content_sha256": "0" * 64, "updated_at": "2026-12-01T00:00:00Z",
            "edges": list(edges)}


def supersedes(from_id, to_id):
    return {"id": "e1", "from_id": from_id, "to_id": to_id, "relation": "supersedes", "direction": "incoming",
            "note": None, "created_by": None, "created_at": "2026-12-02T00:00:00Z", "peer_kind": "plan",
            "peer_slug": "b", "peer_title": "B"}


def test_ended_unit_records_its_successor_resolved_to_the_walked_unit():
    units = walked((UNIT_A, "a", "superseded"), (UNIT_B, "b", "shipped"))
    api = plan_library({ART_A: artifact(ART_A, "a", [supersedes(ART_B, ART_A)]), ART_B: artifact(ART_B, "b")})
    src = snap.read_edges(api, units, units, 1, None)
    assert src.state == "ok", src.reasons
    [row] = src.rows
    assert row["work_unit_id"] == UNIT_A and row["state"] == "ok" and row["lookup"] == "work_unit_slug"
    [edge] = row["edges"]
    assert edge["successor_state"] == "ok" and edge["successor_work_unit_id"] == UNIT_B
    assert src.extra["supersedes_edges"] == 1 and src.extra["successors_unknown"] == 0
    assert snap.recount("edges", {**entry_of(src), "path": "edges.jsonl.gz"}, src.rows) == []


def test_unfound_artifact_is_unknown_never_no_successor():
    units = walked((UNIT_A, "a", "archived"))
    api = plan_library({})
    src = snap.read_edges(api, units, units, 1, None)
    [row] = src.rows
    assert row["state"] == "UNKNOWN" and "no plan artifact names this stem" in row["error"]
    assert src.state == "UNKNOWN" and src.unknown_rows == 1
    # Both keys were asked before UNKNOWN was concluded.
    keys = [next(k for k in ("work_unit_slug", "slug") if k in p) for path, p in api.asked
            if path == snap.PLAN_LIBRARY_PATH]
    assert keys == ["work_unit_slug", "slug"]


def test_unfiltered_page_is_unknown_not_absence():
    units = walked((UNIT_A, "a", "obsolete"))
    api = plan_library({ART_B: artifact(ART_B, "b")}, ignore_filter=True)
    src = snap.read_edges(api, units, units, 1, None)
    assert src.rows[0]["state"] == "UNKNOWN" and "did not apply the filter" in src.rows[0]["error"]


def test_truncated_list_page_is_unknown():
    units = walked((UNIT_A, "a", "obsolete"))
    api = plan_library({ART_A: artifact(ART_A, "a")}, truncated=True)
    assert snap.read_edges(api, units, units, 1, None).rows[0]["state"] == "UNKNOWN"


def test_found_by_slug_on_the_retry_when_work_unit_slug_is_unset():
    units = walked((UNIT_A, "a", "superseded"))
    art = {**artifact(ART_A, "a"), "work_unit_slug": None}
    src = snap.read_edges(plan_library({ART_A: art}), units, units, 1, None)
    assert src.rows[0]["state"] == "ok" and src.rows[0]["lookup"] == "slug" and src.rows[0]["edges"] == []


def test_successor_the_walk_did_not_serve_is_unknown_and_partial():
    units = walked((UNIT_A, "a", "superseded"))
    api = plan_library({ART_A: artifact(ART_A, "a", [supersedes(ART_B, ART_A)]), ART_B: artifact(ART_B, "zz")})
    src = snap.read_edges(api, units, units, 1, None)
    [edge] = src.rows[0]["edges"]
    assert edge["successor_state"] == "UNKNOWN" and "did not serve" in edge["successor_error"]
    assert src.state == "partial" and src.extra["successors_unknown"] == 1
    entry = {**entry_of(src), "path": "edges.jsonl.gz"}
    assert snap.recount("edges", entry, src.rows) == []
    assert any("at least partial" in p for p in snap.recount("edges", {**entry, "state": "ok", "reasons": []},
                                                              src.rows))


def test_refused_credential_makes_every_ended_unit_unknown_and_sends_nothing():
    units = walked((UNIT_A, "a", "superseded"), (UNIT_B, "b", "shipped"))
    api = plan_library({})
    src = snap.read_edges(api, units, units, 1, "the device JWT carries no user_id claim")
    assert api.asked == [] and src.state == "UNKNOWN"
    assert src.rows[0]["state"] == "UNKNOWN" and "user_id" in src.rows[0]["error"]


def test_no_ended_unit_is_an_ok_empty_source():
    units = walked((UNIT_B, "b", "shipped"))
    src = snap.read_edges(plan_library({}), units, units, 1, "refused")
    assert src.state == "ok" and src.rows == []


# --- state: S0 and the edges population ------------------------------------------------

def test_edges_that_do_not_cover_the_walk_make_the_snapshot_unknown():
    units = walked((UNIT_A, "a", "superseded"), (UNIT_B, "b", "obsolete"))
    rows = {"work-units": units, "edges": [{"slug": "a", "work_unit_id": UNIT_A, "state": "ok", "edges": []}]}
    assert "walk served 2" in snap.edges_population_problem(rows)
    rows["edges"].append({"slug": "b", "work_unit_id": UNIT_B, "state": "UNKNOWN"})
    assert snap.edges_population_problem(rows) is None
    rows["edges"].append({"slug": "b", "work_unit_id": UNIT_B, "state": "ok"})
    assert "not one per walked unit" in snap.edges_population_problem(rows)


def test_a_reader_that_raises_leaves_an_unknown_entry_with_its_reason():
    def boom():
        raise RuntimeError("early stop")
    src = snap.guarded_read("edges", "GET x", boom)
    assert src.state == "UNKNOWN" and src.rows == [] and any("early stop" in r for r in src.reasons)


def test_schema_sources_and_legacy_schema_differ_only_by_queue_and_edges():
    assert snap.SOURCES_BY_SCHEMA[snap.SCHEMA] == (*snap.SOURCES_BY_SCHEMA[snap.LEGACY_SCHEMA], "queue", "edges")
    assert snap.SOURCES_BY_SCHEMA[snap.EVALS_PREV_SCHEMA] == snap.SOURCES_BY_SCHEMA[snap.SCHEMA]
    assert snap.PREV_SCHEMAS == ("horizon-snapshot/11", "horizon-snapshot/10", "horizon-snapshot/9", "horizon-snapshot/8")


# --- procedure provenance --------------------------------------------------------------

def pinned_read() -> Path | None:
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


def git(repo, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True,
                          env=env).stdout.strip()


@pytest.fixture
def evals(tmp_path):
    found = pinned_read()
    if found is None:
        pytest.skip("pinned-read.sh not found (set SNAPTEST_PINNED_READ): the provenance check reads through it")
    repo = tmp_path / "evals"
    (repo / "weekly").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "--template=", "--object-format=sha1", "-b", "main", str(repo)], check=True)
    shutil.copy(PROCEDURE, repo / "weekly" / "snapshot.py")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--no-verify", "-m", "procedure")
    return repo, git(repo, "rev-parse", "HEAD"), found


def provenance_args(repo, commit, pinned):
    return argparse.Namespace(evals_root=str(repo), procedure_commit=commit, pinned_read=str(pinned), prev_root=None)


def test_take_accepts_the_procedure_at_a_clean_checkout_of_its_commit(evals):
    repo, commit, pinned = evals
    assert snap.procedure_problem(provenance_args(repo, commit, pinned), PROCEDURE.read_bytes()) is None


def test_take_refuses_a_dirty_evals_checkout(evals):
    repo, commit, pinned = evals
    (repo / "weekly" / "snapshot.py").write_text("# edited\n")
    why = snap.procedure_problem(provenance_args(repo, commit, pinned), PROCEDURE.read_bytes())
    assert why is not None and "changes to tracked files" in why


def test_take_refuses_a_checkout_at_another_commit(evals):
    repo, commit, pinned = evals
    git(repo, "commit", "-q", "--allow-empty", "--no-verify", "-m", "later")
    why = snap.procedure_problem(provenance_args(repo, commit, pinned), PROCEDURE.read_bytes())
    assert why is not None and "not --procedure-commit" in why


def test_take_refuses_running_bytes_the_commit_does_not_hold(evals):
    repo, commit, pinned = evals
    why = snap.procedure_problem(provenance_args(repo, commit, pinned), PROCEDURE.read_bytes() + b"\n# other\n")
    assert why is not None and "is not weekly/snapshot.py at" in why


def test_take_usage_refuses_a_missing_or_short_commit():
    today = snap.utc_today()
    base = dict(out=f"x/{today}", date=today, workers=1, mcp_workers=1, min_credential_minutes=60,
                tenant=None, first=False, limit_units=0, phase=4, prev_root="r", prev_dir=None, rules_root=None)
    for commit, root, needle in ((None, "e", "not a 40-hex commit"), ("abc", "e", "not a 40-hex commit"),
                                 ("a" * 40, None, "--evals-root is required")):
        why = snap.take_usage_problem(argparse.Namespace(**base, procedure_commit=commit, evals_root=root))
        assert why is not None and needle in why, why


def test_procedure_field_must_name_the_evaluator_repo_commit_path_and_digest():
    good = {"repo": snap.EVALS_REPO, "commit": "a" * 40, "path": "weekly/snapshot.py", "sha256": "b" * 64}
    assert snap.procedure_field_problem(good) is None
    for key, value in (("repo", "x/y"), ("commit", "a" * 12), ("path", "ledgers/horizon/snapshot.py"),
                       ("sha256", None)):
        assert snap.procedure_field_problem({**good, key: value}) is not None


# --- compute.py: section 6.1's successor and section 6.2's queue reads ---------------------

S9 = "horizon-snapshot/9"  # the manifest's schema names the edges shape (compute.per_unit_edges)


def per_unit_edges(unit_id, state="ok", edges=()):
    return {"work_unit_id": unit_id, "slug": "x", "status": "superseded", "state": state, "edges": list(edges)}


def test_per_unit_edges_row_counts_the_unit_under_its_successor(tmp_path):
    us = th.base_units() + [th.unit(60, "2026-09-01T00:00:00Z", status="superseded")]
    rows = [per_unit_edges(us[-1]["id"], edges=[{"successor_work_unit_id": us[0]["id"], "successor_state": "ok"}])]
    t = th.build(tmp_path, us, schema=S9, extra={"edges": rows})
    assert t["out_lists"]["counted_under_successor"] == ["2026-unit-0060"]


def test_per_unit_edges_row_not_read_leaves_the_successor_unknown(tmp_path):
    us = th.base_units() + [th.unit(60, "2026-09-01T00:00:00Z", status="superseded")]
    t = th.build(tmp_path, us, schema=S9, extra={"edges": [per_unit_edges(us[-1]["id"], state="UNKNOWN")]})
    assert t["unknown_units"] == [{"slug": "2026-unit-0060", "cohort": "2026-09",
                                   "inputs": ["successor (status snapshot 2026-12-20 could not read the unit's "
                                              "edges)"]}]


def test_ended_unit_with_no_per_unit_row_is_unknown(tmp_path):
    us = th.base_units() + [th.unit(60, "2026-09-01T00:00:00Z", status="superseded"),
                            th.unit(61, "2026-09-01T00:00:00Z", status="obsolete")]
    t = th.build(tmp_path, us, schema=S9, extra={"edges": [per_unit_edges(us[-2]["id"])]})
    assert {"slug": "2026-unit-0061", "cohort": "2026-09",
            "inputs": ["successor (status snapshot 2026-12-20 recorded no edges row for the unit)"]} in t["unknown_units"]
    assert t["failures_with_no_recorded_successor"] == 1  # unit 60: read, and no successor


def test_unresolved_successor_is_unknown_never_no_successor(tmp_path):
    us = th.base_units() + [th.unit(60, "2026-09-01T00:00:00Z", status="superseded")]
    rows = [per_unit_edges(us[-1]["id"], edges=[{"successor_work_unit_id": None, "successor_state": "UNKNOWN"}])]
    t = th.build(tmp_path, us, schema=S9, extra={"edges": rows})
    assert t["unknown_units"] == [{"slug": "2026-unit-0060", "cohort": "2026-09",
                                   "inputs": ["successor (its unit record cannot be read)"]}]


def d_applied_units():
    us = [th.unit(i, "2026-09-01T00:00:00Z", phases=2, shipped="2026-09-10T00:00:00Z") for i in range(40)]
    verds = [th.verdict_row(u, [("2026-09-20T00:00:00Z", "surge", "survived", 10000)]) for u in us[:30]]
    verds += [th.verdict_row(u) for u in us[30:]]
    return us, verds


def queue_rows(selected_ids):
    return [{"work_unit_id": uid, "slug": "x", "selection": "sampled", "bucket": "S", "list": "selected"}
            for uid in selected_ids]


def build_with_queue(tmp_path, us, verds, rows, *, truncated=False, window_from="2025-12-20T00:00:00Z", schema=None):
    th.build(tmp_path, us, verds=verds, extra={"queue": rows}, **({"schema": schema} if schema else {}))
    manifest_path = tmp_path / "2026-12-20" / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["files"]["queue"].update(detail_truncated=truncated,
                                      detail_window={"days": 365, "from": window_from, "to": th.TAKEN})
    manifest_path.write_text(json.dumps(manifest, sort_keys=True))
    return compute.build(tmp_path, "2026-12-20", "f" * 40, th.PINS)


def test_completion_counts_drawn_units_not_yet_verified(tmp_path):
    us, verds = d_applied_units()
    t = build_with_queue(tmp_path, us, verds, queue_rows([u["id"] for u in us[30:35]]))
    c = t["cohorts"]["2026-09"]["cells"]["2"]
    assert c["d"] == "applied"
    assert c["completion"] == {"verified": 30, "drawn_not_verified": 5, "share": pytest.approx(30 / 35)}
    assert c["requested_first"] == {"units": 0, "listed_as_drawn": 0, "not_listed": 0, "draw_unknown": 0}


def test_a_schema_10_snapshot_reads_completion_as_a_number(tmp_path):
    # The plan's done-when: a whole paged walk (truncated false) in a horizon-snapshot/10 snapshot gives section
    # 6.2's completion a number for a (d)-applied cohort, and compute reads its edges per unit, not per edge.
    us, verds = d_applied_units()
    t = build_with_queue(tmp_path, us, verds, queue_rows([u["id"] for u in us[30:35]]), schema="horizon-snapshot/10")
    c = t["cohorts"]["2026-09"]["cells"]["2"]
    assert c["d"] == "applied"
    assert c["completion"] == {"verified": 30, "drawn_not_verified": 5, "share": pytest.approx(30 / 35)}


def test_a_rewritten_snapshot_reproduces_the_intervals_of_the_one_it_replaced(tmp_path):
    # The bootstrap is seeded by the manifest sha256; redact changes that hash and records the one it replaced.
    # Success falls with size here, so the intervals are numbers the draws move.
    us = [th.unit(i, "2026-09-01T00:00:00Z", phases=2 ** (i % 4),
                  shipped="2026-09-10T00:00:00Z" if i // 4 % 10 < (9, 7, 4, 2)[i % 4] else None) for i in range(80)]
    taken = build_with_queue(tmp_path, us, [th.verdict_row(u) for u in us], queue_rows([]),
                             schema="horizon-snapshot/10")
    path = tmp_path / "2026-12-20" / "manifest.json"
    manifest = json.loads(path.read_text())
    seed = hashlib.sha256(path.read_bytes()).hexdigest()
    drawn = {}
    for name, redaction in (("rewritten", {"seed_manifest_sha256": seed}), ("other", {})):
        path.write_text(json.dumps({**manifest, "redaction": redaction}, sort_keys=True))
        drawn[name] = compute.build(tmp_path, "2026-12-20", "f" * 40, th.PINS)
    assert {k: v for k, v in drawn["rewritten"].items() if k != "provenance"} == {
        k: v for k, v in taken.items() if k != "provenance"}
    assert drawn["other"]["cohorts"] != taken["cohorts"], "the seed changes no interval here, so the equality above shows nothing"


def test_truncated_queue_makes_completion_unknown(tmp_path):
    us, verds = d_applied_units()
    t = build_with_queue(tmp_path, us, verds, queue_rows([]), truncated=True)
    c = t["cohorts"]["2026-09"]["cells"]["2"]
    assert c["d"] == "applied" and c["completion"].startswith("UNKNOWN (queue read truncated")


def test_queue_window_after_first_shipped_makes_completion_unknown(tmp_path):
    us, verds = d_applied_units()
    t = build_with_queue(tmp_path, us, verds, queue_rows([]), window_from="2026-10-01T00:00:00Z")
    assert t["cohorts"]["2026-09"]["cells"]["2"]["completion"].startswith("UNKNOWN (the queue read's window")


def test_requested_first_draw_reads_from_a_queue_taken_before_the_verdict(tmp_path):
    us, verds = d_applied_units()
    early = tmp_path / "chain"
    # Snapshot 1, before the requested verdicts, lists unit 30 as selected; snapshot 2 is the reading one.
    verds2 = list(verds)
    for k in (30, 31):
        verds2[k] = th.verdict_row(us[k], [("2026-11-01T00:00:00Z", "requested", "survived", 10000)])
    th.write_snapshot(early, "2026-10-20", us, [th.citation(u) for u in us], verds,
                      extra={"queue": queue_rows([us[30]["id"]])}, taken="2026-10-20T00:00:00Z")
    first_manifest = early / "2026-10-20" / "manifest.json"
    m = json.loads(first_manifest.read_text())
    m["files"]["queue"].update(detail_truncated=False,
                               detail_window={"from": "2025-10-20T00:00:00Z", "to": "2026-10-20T00:00:00Z"})
    first_manifest.write_text(json.dumps(m, sort_keys=True))
    prev = hashlib.sha256(first_manifest.read_bytes()).hexdigest()
    th.write_snapshot(early, "2026-12-20", us, [th.citation(u) for u in us], verds2, prev=prev)
    t = compute.build(early, "2026-12-20", "f" * 40, th.PINS)
    c = t["cohorts"]["2026-09"]["cells"]["2"]
    assert c["requested_first"] == {"units": 2, "listed_as_drawn": 1, "not_listed": 1, "draw_unknown": 0}
    # The reading snapshot recorded no queue: completion says so, as before.
    assert c["completion"] == compute.NO_QUEUE


def test_without_any_queue_both_read_the_unchanged_unknown(tmp_path):
    us, verds = d_applied_units()
    c = th.build(tmp_path, us, verds=verds)["cohorts"]["2026-09"]["cells"]["2"]
    assert c["requested_first"] == c["completion"] == "UNKNOWN (no queue.jsonl in the snapshot)"


# --- compute reads every schema the procedure writes, and refuses one it does not know -----

def test_compute_knows_the_schema_the_procedure_writes():
    known = (*compute.PER_EDGE_SCHEMAS, *compute.PER_UNIT_EDGES_SCHEMAS)
    assert snap.SCHEMA in known, "a weekly/snapshot.py schema bump must add its schema to horizon/compute.py"
    assert snap.LEGACY_SCHEMA in known


def test_an_unknown_schema_is_refused_not_read_as_edges():
    class Stub:
        date = "2027-01-01"
        manifest = {"schema": "horizon-snapshot/99"}

    with pytest.raises(compute.UnknownSchema):
        compute.per_unit_edges(Stub())  # type: ignore[arg-type]
    Stub.manifest = {"schema": "horizon-snapshot/9"}
    assert compute.per_unit_edges(Stub()) is True  # type: ignore[arg-type]
    Stub.manifest = {"schema": "horizon-snapshot/8"}
    assert compute.per_unit_edges(Stub()) is False  # type: ignore[arg-type]


def tool_coord(answers):
    """A snapshot.Coord whose request() serves one scripted tool result per call."""
    coord = object.__new__(snap.Coord)
    coord.sent, coord.retries, coord.lock = 0, 0, threading.Lock()

    def request(method, path, body=None, door=None, **_):
        is_error, text = answers[min(coord.sent, len(answers) - 1)]
        coord.sent += 1
        return 200, {"result": {"isError": is_error, "content": [{"type": "text", "text": text}]}}

    coord.request = request
    return coord


RETRYABLE_REFUSAL = (True, '{"error": "pool exhausted", "retryable": true}')
LONG_RETRYABLE_REFUSAL = (True, '{"error": "' + "x" * 700 + '", "retryable": true}')  # the flag past the cut


@pytest.mark.parametrize("refusal", [RETRYABLE_REFUSAL, LONG_RETRYABLE_REFUSAL])
def test_a_retryable_tool_refusal_is_asked_again(monkeypatch, refusal):
    slept = []
    monkeypatch.setattr(snap.time, "sleep", slept.append)
    coord = tool_coord([refusal, (False, '{"total": 3}')])
    assert coord.tool("coord_pr_status", {}) == ({"total": 3}, None)
    assert coord.sent == 2 and coord.retries == 1 and slept == [snap.TOOL_RETRY_DELAYS[0]]


@pytest.mark.parametrize("answer, asks", [
    (RETRYABLE_REFUSAL, len(snap.TOOL_RETRY_DELAYS) + 1),
    ((True, '{"error": "no such gate", "retryable": false}'), 1),
])
def test_a_tool_refusal_that_stands_is_returned_as_the_error(monkeypatch, answer, asks):
    monkeypatch.setattr(snap.time, "sleep", lambda _: None)
    coord = tool_coord([answer])
    assert coord.tool("coord_pr_status", {}) == (None, answer[1])
    assert coord.sent == asks
