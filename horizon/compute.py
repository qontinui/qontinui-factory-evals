"""The horizon table: success per size bucket per monthly authoring cohort.

    python -m horizon.compute <snapshots dir> <date> --out <dir> --script-commit <40-hex>
                              [--pins <pins.json>]

Reads the snapshot `<snapshots dir>/<date>/` of qontinui-dev-notes
`ledgers/horizon/snapshots/` and every earlier snapshot its `prev` chain names,
checks each link and each file against its manifest's sha256, and writes
`table.json` and `table.md` into `--out`. It reads no network, no clock and no environment: the reading time is
the end of the snapshot's own take (`manifest.json` `taken.ended`), and every
random draw comes from `random.Random(int(<manifest sha256>, 16))`, or from the
hash `redaction.seed_manifest_sha256` when a rewritten snapshot names one. So the
same snapshot and the same commit give the same bytes (plan Phase 3's gate).

DEFINITIONS.md governs every rule here; the section numbers below are its
sections, and THRESHOLDS.toml supplies every number. The rules that read an
input the snapshot does not carry apply nothing in its place:

* (c) "its lands held" needs both `reverts.jsonl.gz` readable and every
  red-main episode attributed to lands (a `traced_lands` list on each row).
  Snapshot schema 8 carries neither, so (c) is not applied, and the table says
  so (section 6.3).
* An archived, obsolete or superseded unit is judged only from the
  `supersedes` edges its status snapshot recorded in `edges.jsonl.gz`
  (section 6.1). Without that file its outcome is UNKNOWN (out reason 5),
  listed per unit, never a failure. Snapshot schema 9 writes one row per
  ended unit (its `state`, and its `edges`, each with `successor_state`); a
  row whose state is not ok, an ended unit with no row there, or an edge
  whose successor could not be read leaves that unit's successor UNKNOWN.
* The requested-first draw and completion (section 6.2) read
  `queue.jsonl.gz` (snapshot schema 9 or later; from schema 10 the read walks
  every page of the door and records `truncated` false only for a whole walk).
  Without it, in every snapshot of the chain for requested-first and in the
  reading snapshot for completion, both read UNKNOWN beside `f`. A queue read
  is whole only when its entry is ok and records `truncated` false; one that
  is not makes completion UNKNOWN,
  and gives no reading of a requested-first unit's draw.

Two numerical conventions, stated because they decide outputs:

* A fitted slope with `b1 > -1e-9` reads "no crossing" (section 7's
  `b1 >= 0`): a fit whose outcomes do not vary with size lands at a slope of
  about 1e-16 of either sign, which is zero.
* The bootstrap resamples units with `rng.randrange(n)`, n times per draw,
  over the cohort's units sorted by slug, cohort by cohort in month order from
  one generator.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import platform
import random
import tomllib
from fractions import Fraction
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from horizon import stats

SCHEMA = "horizon-table/1"
ROOT = Path(__file__).resolve().parent.parent
BUCKETS = ["1", "2", "3", "4-5", "6-8", "9+"]
ENDED_STATUSES = {"archived", "obsolete", "superseded"}
DRAW_SELECTIONS = {"sampled", "surge"}
FAILING_VERDICTS = {"refuted", "unverifiable"}
REPORT_WALK = 4335  # the report's walk of 2026-12-07 (DEFINITIONS.md section 3)
SLOPE_ZERO = 1e-12
E2_WINDOW = ("2026-10-05", "2026-11-03")  # ship weeks 10-05 to 11-02 (plan Phase 3a, vetted 2026-12-10)
E2_REFERENCE = 162
DAY = timedelta(days=1)


# --- reading -----------------------------------------------------------------------

def ts(value):
    """Parse an RFC 3339 stamp; None stays None (UNKNOWN, never a date)."""
    if value is None:
        return None
    text = str(value).replace("Z", "+00:00")
    if "." in text:
        head, _, tail = text.partition(".")
        frac = "".join(ch for ch in tail if ch.isdigit())
        zone = tail[len(frac):]
        text = f"{head}.{frac[:6].ljust(6, '0')}{zone}"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def iso(dt):
    return None if dt is None else dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def bucket(size: int) -> str:
    if size <= 3:
        return str(size)
    if size <= 5:
        return "4-5"
    if size <= 8:
        return "6-8"
    return "9+"


class Snapshot:
    """One snapshot directory: its manifest and the files it lists."""

    def __init__(self, path: Path, verify: bool = True):
        self.path = path
        raw = (path / "manifest.json").read_bytes()
        self.manifest_sha256 = hashlib.sha256(raw).hexdigest()
        self.manifest = json.loads(raw)
        self.date = self.manifest["date"]
        self.taken = ts(self.manifest["taken"]["ended"])
        self._cache: dict[str, object] = {}
        if verify:
            self.verify()

    def verify(self) -> None:
        """Refuse a file whose bytes are not the ones its manifest hashed.

        A file the manifest lists as readable must carry a sha256; one with
        none is refused, never read unchecked.
        """
        for name, entry in self.manifest.get("files", {}).items():
            p = self._file(name)
            if p is None:
                continue
            if not entry.get("sha256"):
                if self.readable(name):
                    raise SystemExit(f"{self.date}/{p.name}: listed as readable with no sha256")
                continue
            raw = p.read_bytes()
            data = gzip.decompress(raw) if p.suffix == ".gz" else raw
            if hashlib.sha256(data).hexdigest() != entry["sha256"]:
                raise SystemExit(f"{self.date}/{p.name}: sha256 differs from its manifest entry")

    def state(self, name: str) -> str:
        entry = self.manifest.get("files", {}).get(name)
        if entry is None:
            return "absent"
        return entry.get("state") or "UNKNOWN"

    def readable(self, name: str) -> bool:
        return self.state(name) in ("ok", "partial") and self._file(name) is not None

    def _file(self, name: str) -> Path | None:
        for suffix in (".jsonl.gz", ".json.gz", ".jsonl", ".json"):
            p = self.path / f"{name}{suffix}"
            if p.exists():
                return p
        return None

    def rows(self, name: str) -> list:
        """Rows of a file the manifest lists as readable; a caller checks `readable` first."""
        if name not in self._cache:
            p = self._file(name) if self.readable(name) else None
            if p is None:
                self._cache[name] = []
            else:
                data = gzip.decompress(p.read_bytes()) if p.suffix == ".gz" else p.read_bytes()
                text = data.decode("utf-8")
                if ".jsonl" in p.name:
                    self._cache[name] = [json.loads(l) for l in text.splitlines() if l.strip()]
                else:
                    self._cache[name] = [json.loads(text)]
        return self._cache[name]  # type: ignore[return-value]

    def index(self, name: str) -> dict:
        """Rows of a per-unit file keyed by work-unit id."""
        key = f"idx:{name}"
        if key not in self._cache:
            self._cache[key] = {r.get("work_unit_id") or r.get("id"): r for r in self.rows(name)}
        return self._cache[key]  # type: ignore[return-value]


def chain(snapshots_dir: Path, date: str) -> list[Snapshot]:
    """The snapshot and every earlier one its `prev` links name, oldest first.

    A `prev` that names no sibling directory is a broken chain: the script
    refuses rather than freeze membership from the wrong first snapshot.
    """
    current = snapshots_dir / date
    snaps = [Snapshot(current)]
    siblings = {}
    for d in sorted(snapshots_dir.iterdir()):
        if d.is_dir() and (d / "manifest.json").exists() and d != current:
            s = Snapshot(d, verify=False)  # only chain members are verified
            siblings[s.manifest_sha256] = s
    while snaps[0].manifest.get("prev"):
        prev = snaps[0].manifest["prev"]
        if prev not in siblings:
            raise SystemExit(f"broken chain: {snaps[0].date} names prev {prev}, found in no sibling")
        member = siblings.pop(prev)
        member.verify()
        snaps.insert(0, member)
    return snaps


# --- judging -----------------------------------------------------------------------

def lands_of(citation_row) -> tuple[list[datetime], int]:
    """Coord land times of a unit's cited PRs, and the count whose time is unreadable.

    A land time is coord's stamp where `merged_at_state` makes it a reading
    (Phase 1's amendment); any other state is counted, never read as no land.
    """
    times, unreadable = [], 0
    for c in (citation_row or {}).get("citations", []) or []:
        card = c.get("coord_pr") or {}
        state = card.get("merged_at_state")
        if state == "reading" and card.get("merged_at"):
            times.append(ts(card["merged_at"]))
        elif state != "reading" and card.get("pr_state") != "open":
            unreadable += 1
    return sorted(times), unreadable


def first_rows(snaps: list[Snapshot]) -> dict[str, tuple[Snapshot, dict]]:
    """For each unit id, the first snapshot whose row carries an authored_at.

    A chain member whose work-units cannot be read freezes nothing; `build`
    names every such member in the provenance.
    """
    first: dict[str, tuple[Snapshot, dict]] = {}
    for s in snaps:
        for row in s.rows("work-units"):
            if row.get("authored_at") and row["id"] not in first:
                first[row["id"]] = (s, row)
    return first


def status_snapshot(snaps: list[Snapshot], authored: datetime) -> Snapshot:
    """The first snapshot at or after authored_at + 28 days; the first stands in."""
    due = authored + 28 * DAY
    for s in snaps:
        if s.taken >= due:
            return s
    return snaps[-1]


# one edges row per ended unit
PER_UNIT_EDGES_SCHEMAS = ("horizon-snapshot/9", "horizon-snapshot/10", "horizon-snapshot/11")
PER_EDGE_SCHEMAS = (None, "horizon-snapshot/8")  # one row per edge (no manifest schema: a hand-built fixture)


class UnknownSchema(ValueError):
    """A snapshot whose manifest names a schema this script does not know how to read."""


def interval_seed(s: Snapshot) -> int:
    """What the bootstrap intervals are drawn from: the snapshot's manifest sha256. A snapshot `weekly/snapshot.py
    redact` rewrote after it was published has another one, and records the hash it replaced, so its table still
    reproduces the intervals published from it."""
    redaction = s.manifest.get("redaction")
    seed = redaction.get("seed_manifest_sha256") if isinstance(redaction, dict) else None
    return int(seed if seed is not None else s.manifest_sha256, 16)


def per_unit_edges(s: Snapshot) -> bool:
    """Whether the snapshot's edges file has one row per ended unit, decided by its manifest's `schema` and never by
    its rows: a schema-9 file with no rows still records that no ended unit was read. A schema in neither list is
    refused rather than read in the wrong shape (a per-unit row read as an edge carries no successor, so every ended
    unit would fail instead of reading UNKNOWN); a weekly/snapshot.py schema bump must add its schema here."""
    schema = s.manifest.get("schema")
    if schema in PER_UNIT_EDGES_SCHEMAS:
        return True
    if schema in PER_EDGE_SCHEMAS:
        return False
    raise UnknownSchema(f"snapshot {s.date}: manifest schema {schema!r} is not one compute.py reads "
                        f"(known: {', '.join(str(x) for x in (*PER_EDGE_SCHEMAS, *PER_UNIT_EDGES_SCHEMAS))})")


def edges_of(s: Snapshot) -> dict | None:
    """`supersedes` edges a snapshot recorded, by unit id; None when it recorded none.

    The manifest's `schema` names the shape. Before schema 9, one row per edge
    (`work_unit_id`, `successor_work_unit_id`). From schema 9, one row per
    ended unit carrying an `edges` list: there each edge is listed under the
    unit, and `edges_unread` names the units whose successor was not read.
    """
    if not s.readable("edges"):
        return None
    key = "edges:by_unit"
    if key not in s._cache:
        by_unit = defaultdict(list)
        per_unit = per_unit_edges(s)
        for r in s.rows("edges"):
            if per_unit:
                ok = r.get("state") == "ok" and isinstance(r.get("edges"), list)
                by_unit[r.get("work_unit_id")].extend(r["edges"] if ok else [])
            else:
                by_unit[r["work_unit_id"]].append(r)
        s._cache[key] = by_unit
    return s._cache[key]  # type: ignore[return-value]


def edges_unread(s: Snapshot, uid: str) -> str | None:
    """Why a snapshot's edges do not say whether the ended unit has a successor, or None.

    Only the per-unit shape (schema 9, by the manifest) records it: a unit whose
    row is not ok or carries no `edges` list, or that has no row, was not read;
    so an empty schema-9 file leaves every ended unit's successor UNKNOWN. The
    per-edge shape has no such record, and is read as it always was.
    """
    if not s.readable("edges") or not per_unit_edges(s):
        return None
    mine = [r for r in s.rows("edges") if r.get("work_unit_id") == uid]
    if not mine:
        return f"successor (status snapshot {s.date} recorded no edges row for the unit)"
    if any(r.get("state") != "ok" or not isinstance(r.get("edges"), list) for r in mine):
        return f"successor (status snapshot {s.date} could not read the unit's edges)"
    return None


def queue_view(s: Snapshot) -> dict | None:
    """A snapshot's read of coord's verification queue, or None when it recorded none.

    {"whole": False, "why": ...} when the read is not the whole candidate list
    (an entry not ok, or `truncated` not false); else {"whole": True,
    "window_from": the window's start, "selected": ids listed as selected,
    "listed": every id listed}.
    """
    if s.state("queue") == "absent":
        return None
    entry = s.manifest["files"]["queue"]
    if entry.get("state") != "ok" or not s.readable("queue"):
        return {"whole": False, "why": f"queue {s.state('queue')} in snapshot {s.date}"}
    if entry.get("detail_truncated") is not False:
        return {"whole": False, "why": f"queue read truncated in snapshot {s.date}"}
    window = entry.get("detail_window")
    window_from = ts(window.get("from")) if isinstance(window, dict) else None
    if window_from is None:
        return {"whole": False, "why": f"queue read in snapshot {s.date} records no window start"}
    rows = s.rows("queue")
    return {"whole": True, "window_from": window_from,
            "selected": {r.get("work_unit_id") for r in rows if r.get("list") == "selected"},
            "listed": {r.get("work_unit_id") for r in rows}}


def judged_at(snaps: list[Snapshot], uid: str, authored: datetime) -> Snapshot | None:
    """The first snapshot at which the unit was mature (section 3, out reason 4).

    Lands are the (c) door's input. Where a snapshot's citations cannot be
    read, or a land time is unreadable, the 14-day part of maturity cannot be
    read either; it exists for (c), which is then not applied to the unit
    (section 6.3), so maturity falls back to the 42 days and the readable lands.
    """
    for s in snaps:
        if s.taken < authored + 42 * DAY:
            continue
        cit = s.index("citations").get(uid) if s.readable("citations") else None
        lands, _ = lands_of(cit)
        if all(s.taken - t >= 14 * DAY for t in lands):
            return s
    return None


def pi_for(unit_verdicts, all_draws, first_shipped, cutoff):
    """The unit's chance of being drawn (section 6.2), or None when unreadable."""
    rates = []
    if first_shipped is not None:
        end = first_shipped + 28 * DAY
        rates += [bp for (t, bp, _sel) in all_draws if first_shipped <= t <= end and t <= cutoff]
    rates += [v.get("effective_rate_bp") for v in unit_verdicts if ts(v["created_at"]) <= cutoff]
    if not rates or any(r is None for r in rates):
        return None, False
    best = max(rates)
    if best <= 0:
        return None, False
    surge = any(sel == "surge" and bp == best for (t, bp, sel) in all_draws
                if first_shipped is not None and first_shipped <= t <= first_shipped + 28 * DAY
                and t <= cutoff) \
        or any(v.get("selection") == "surge" and v.get("effective_rate_bp") == best for v in unit_verdicts)
    return best / 10000.0, surge


def judge(snaps: list[Snapshot], thresholds: dict) -> dict:
    cur = snaps[-1]
    T = cur.taken
    if not cur.readable("work-units"):
        raise SystemExit(f"{cur.date}: work-units is {cur.state('work-units')}; nothing can be judged")
    units = {r["id"]: r for r in cur.rows("work-units")}
    first = first_rows(snaps)
    verdict_rows = cur.index("verdicts") if cur.readable("verdicts") else {}
    citation_rows = cur.index("citations") if cur.readable("citations") else {}

    c_applied, c_reason = False, None
    if not cur.readable("reverts"):
        c_reason = f"reverts {cur.state('reverts')}: no revert_probe reader in the snapshot"
    elif not cur.readable("red-main"):
        c_reason = f"red-main {cur.state('red-main')}"
    elif any("traced_lands" not in r for r in cur.rows("red-main")):
        c_reason = "red-main episodes carry no land attribution (no traced_lands)"
    else:
        c_applied = True
    reverted, red_traced = defaultdict(list), defaultdict(list)
    if c_applied:
        for r in cur.rows("reverts"):
            reverted[f"{r['repo']}#{r['pr_number']}"].append(ts(r["probed_at"]))
        for r in cur.rows("red-main"):
            for land in r["traced_lands"]:
                red_traced[land].append(ts(r["first_seen_at"]))

    # Section 6.2's queue reads: the reading snapshot's for completion, and
    # every chain member's for a requested-first unit's draw.
    cur_queue = queue_view(cur)
    chain_queues = [(x.taken, q) for x in snaps if (q := queue_view(x)) is not None]
    all_draws = []
    for row in (cur.rows("verdicts") if cur.readable("verdicts") else []):
        for v in row.get("verdicts") or []:
            if v.get("selection") in DRAW_SELECTIONS:
                all_draws.append((ts(v["created_at"]), v.get("effective_rate_bp"), v["selection"]))

    out = {k: [] for k in ("no_size", "pr_predates_authored", "counted_under_successor", "pending", "unknown")}
    judged = []
    not_authored = 0
    unknown_rows = []
    drift = Counter()
    e2 = []
    e2_verdicts_unreadable = 0
    later_edges_not_applied = 0
    e2_lo, e2_hi = ts(E2_WINDOW[0] + "T00:00:00Z"), ts(E2_WINDOW[1] + "T00:00:00Z")
    # Membership is frozen (section 3): every unit any snapshot in the chain
    # froze in is walked, including one the reading snapshot no longer carries.
    ids = set(units) | set(first)

    def slug_of(u):
        return (units.get(u) or first[u][1]).get("slug") or u

    for uid in sorted(ids, key=lambda u: (slug_of(u), u)):
        if uid not in first:
            not_authored += 1
            continue
        _first_snapshot, frow = first[uid]
        authored = ts(frow["authored_at"])
        slug = slug_of(uid)
        row = units.get(uid)
        if row is None:
            out["unknown"].append(slug)
            unknown_rows.append({"slug": slug, "cohort": authored.strftime("%Y-%m"),
                                 "inputs": [f"unit record (absent from the reading snapshot {cur.date})"]})
            continue
        # E2 (plan Phase 3a): every authored unit first shipped in the window,
        # scored by its earliest lane draw, whether or not it is judged.
        fs = ts(row.get("first_shipped_at"))
        vr = verdict_rows.get(uid) or {}
        e2_draws = [v for v in vr.get("verdicts") or [] if v.get("selection") in DRAW_SELECTIONS]
        if fs and e2_lo <= fs < e2_hi and vr.get("state") != "ok":
            e2_verdicts_unreadable += 1
        elif fs and e2_lo <= fs < e2_hi and e2_draws:
            earliest = min(e2_draws, key=lambda v: (ts(v["created_at"]), v.get("id") or ""))
            e2_cit = citation_rows.get(uid)
            e2_c = None
            if c_applied and e2_cit and e2_cit.get("state") == "ok" and not lands_of(e2_cit)[1]:
                e2_c = True
                for cc in e2_cit.get("citations") or []:
                    card = cc.get("coord_pr") or {}
                    if card.get("merged_at_state") == "reading" and card.get("merged_at"):
                        land = ts(card["merged_at"])
                        key = f"{cc.get('repo')}#{cc.get('pr_number')}"
                        if any(land <= h <= land + 14 * DAY for h in reverted.get(key, []) + red_traced.get(key, [])):
                            e2_c = False
            e2.append({"slug": slug,
                       "ab": fs <= authored + 28 * DAY and row.get("last_shipped_retracted_at") is None,
                       "c": e2_c, "survived": earliest.get("verdict") not in FAILING_VERDICTS})
        phases = (frow.get("metadata") or {}).get("phases")
        size = len(phases) if isinstance(phases, list) else 0
        if row.get("authored_at") != frow.get("authored_at"):
            drift["authored_at_moved_or_filled"] += 1
        now_phases = (row.get("metadata") or {}).get("phases")
        if isinstance(now_phases, list) and len(now_phases) != size:
            drift["size_changed_since_first_snapshot"] += 1
        cit = citation_rows.get(uid)
        declared = ((cit or {}).get("delivery") or {}).get("phases_declared")
        if declared is not None and declared != size:
            drift["size_differs_from_delivery_phases_declared"] += 1
        if size == 0:
            out["no_size"].append(slug)
            continue
        lands, unreadable_lands = lands_of(cit)
        if lands and lands[0] < authored:
            out["pr_predates_authored"].append({"slug": slug, "judged_by": "earliest coord land time"})
            continue
        jat = judged_at(snaps, uid, authored)
        if jat is None:
            out["pending"].append(slug)
            continue
        cohort = authored.strftime("%Y-%m")
        missing = []
        # Doors of (c) and (d) (section 6.3): an unreadable one leaves the unit
        # judged and that condition not applied to it, never out reason 5.
        # The judging snapshot's citations decide which lands were "recorded
        # when judged"; unreadable there, (c) cannot be read for the unit.
        c_door_ok = (cit is not None and cit.get("state") == "ok" and unreadable_lands == 0
                     and jat.readable("citations")
                     and (jat.index("citations").get(uid) or {}).get("state") == "ok")
        vrow = verdict_rows.get(uid)
        d_door_ok = vrow is not None and vrow.get("state") == "ok"
        sshot = status_snapshot(snaps, authored)
        srow = sshot.index("work-units").get(uid) if sshot.readable("work-units") else None
        if srow is None:
            missing.append(f"status (unit absent from status snapshot {sshot.date})")
        elif "status" not in srow:
            missing.append(f"status (no status in status snapshot {sshot.date})")
        status = (srow or {}).get("status")
        ended = status in ENDED_STATUSES
        s_edges = edges_of(sshot)
        if ended and s_edges is None:
            missing.append(f"successor (status snapshot {sshot.date} recorded no edges)")
        elif ended and (why_edges := edges_unread(sshot, uid)) is not None:
            missing.append(why_edges)
        if "first_shipped_at" not in row or "last_shipped_retracted_at" not in row:
            missing.append("unit record")
        if missing:
            out["unknown"].append(slug)
            unknown_rows.append({"slug": slug, "cohort": cohort, "inputs": missing})
            continue
        first_shipped = ts(row.get("first_shipped_at"))
        a = first_shipped is not None and first_shipped <= authored + 28 * DAY
        b = row.get("last_shipped_retracted_at") is None
        c = cmp_c = None
        if c_applied and c_door_ok:
            c = cmp_c = True
            for cc in (cit.get("citations") or []):
                key = f"{cc.get('repo')}#{cc.get('pr_number')}"
                card = cc.get("coord_pr") or {}
                if card.get("merged_at_state") != "reading" or not card.get("merged_at"):
                    continue
                land = ts(card["merged_at"])
                hits = reverted.get(key, []) + red_traced.get(key, [])
                failed = any(land <= h <= land + 14 * DAY for h in hits)
                if failed and land <= authored + 28 * DAY:
                    cmp_c = False  # section 6.4: lands within 28 days, each with its own 14
                if land > jat.taken and T - land < 14 * DAY:
                    continue  # recorded after judging, not yet 14 days old: pending
                if failed:
                    c = False
        status_fail = False
        if ended:
            succ = [e for e in s_edges.get(uid, []) if e.get("successor_work_unit_id")]
            cur_edges = edges_of(cur)
            def canon(es):
                return sorted(json.dumps(e, sort_keys=True) for e in es)
            if cur_edges is not None and canon(cur_edges.get(uid, [])) != canon(s_edges.get(uid, [])):
                later_edges_not_applied += 1
            ok_succ = False
            # An edge whose successor could not be resolved (schema 9's
            # successor_state) is a successor not read, never "none".
            succ_unreadable = any(e.get("successor_state") not in (None, "ok") for e in s_edges.get(uid, []))
            for e in succ:
                sid = e["successor_work_unit_id"]
                srow2 = units.get(sid)
                if srow2 is None or "first_shipped_at" not in srow2:
                    succ_unreadable = True  # never defaulted to "did not ship" (section 6.3)
                    continue
                if sid not in first:
                    continue  # read, but with no authored_at it has no cohort: not a same-cohort successor
                s_auth = ts(first[sid][1]["authored_at"])  # frozen, as membership is
                s_ship = ts(srow2.get("first_shipped_at"))
                if s_auth.strftime("%Y-%m") == cohort and s_ship and s_ship <= s_auth + 28 * DAY:
                    ok_succ = True
            if not ok_succ and succ_unreadable:
                out["unknown"].append(slug)
                unknown_rows.append({"slug": slug, "cohort": cohort,
                                     "inputs": ["successor (its unit record cannot be read)"]})
                continue
            if ok_succ:
                out["counted_under_successor"].append(slug)
                continue
            status_fail = True
        verdicts = (vrow.get("verdicts") or []) if d_door_ok else []
        draws = [v for v in verdicts if v.get("selection") in DRAW_SELECTIONS and ts(v["created_at"]) <= T]
        other = [v for v in verdicts if v.get("selection") not in DRAW_SELECTIONS]
        pi, surge = (None, False)
        if draws:
            pi, surge = pi_for(draws, all_draws, first_shipped, T)
        cmp_cut = authored + 42 * DAY
        cmp_snap = next((x for x in snaps if x.taken >= cmp_cut), snaps[0] if cmp_cut < snaps[0].taken else None)
        cmp_row = cmp_snap.index("work-units").get(uid) if cmp_snap else None
        cmp_draws = [v for v in draws if ts(v["created_at"]) <= cmp_cut]
        # Section 6.2: completion (drawn in the reading snapshot's queue and
        # not yet verified) and a requested-first unit's draw.
        if cur_queue is None:
            q_completion = "absent"
        elif not cur_queue["whole"]:
            q_completion = f"UNKNOWN ({cur_queue['why']})"
        elif first_shipped is None or first_shipped < cur_queue["window_from"]:
            q_completion = "UNKNOWN (the queue read's window starts after the cell's earliest first_shipped_at)"
        else:
            q_completion = uid in cur_queue["selected"]
        first_verdict = min(verdicts, key=lambda v: (ts(v["created_at"]), v.get("id") or ""), default=None)
        q_requested = "absent" if not chain_queues else None
        if chain_queues and first_verdict is not None and first_verdict.get("selection") == "requested":
            fv_at = ts(first_verdict["created_at"])
            before = [q for (t, q) in chain_queues if t < fv_at and q["whole"]
                      and first_shipped is not None and q["window_from"] <= first_shipped]
            q_requested = ("listed" if any(uid in q["selected"] for q in before)
                           else "not_listed" if before else "unknown")
        # Section 6.4: a comparison reading counts only verdicts recorded by authored_at + 42 days, so a unit whose
        # first verdict came later has no requested-first verdict in it.
        cmp_q_requested = (q_requested if first_verdict is not None and ts(first_verdict["created_at"]) <= cmp_cut
                           else "absent" if not chain_queues else None)
        cmp_pi, cmp_surge = (None, False)
        if cmp_draws:
            cmp_pi, cmp_surge = pi_for(cmp_draws, all_draws, first_shipped, cmp_cut)
        judged.append({
            "slug": slug, "id": uid, "cohort": cohort, "size": size, "bucket": bucket(size),
            "a": a, "b": b, "c": c, "status": status, "status_fail": status_fail,
            "status_snapshot": sshot.date, "stand_in": authored + 28 * DAY < snaps[0].taken,
            "c_input_unknown": c_applied and not c_door_ok, "d_input_unknown": not d_door_ok,
            "sampled": bool(draws), "d_fail": any(v.get("verdict") in FAILING_VERDICTS for v in draws),
            "pi": pi, "pi_surge": surge, "other_verdicts": len(other),
            "repos": sorted((frow.get("metadata") or {}).get("repos") or []),
            "authored_at": authored, "first_shipped_at": first_shipped,
            "unreadable_lands": unreadable_lands, "lands": lands,
            "survived": None if not draws else
            min(draws, key=lambda v: (ts(v["created_at"]), v.get("id") or ""))["verdict"] not in FAILING_VERDICTS,
            "draws": [(ts(v["created_at"]), v.get("verdict")) for v in draws],
            "retracted_at": ts(row.get("last_shipped_retracted_at")),
            "q_completion": q_completion, "q_requested": q_requested,
            "cmp": None if cmp_row is None else {
                "b": cmp_row.get("last_shipped_retracted_at") is None, "c": cmp_c,
                "sampled": bool(cmp_draws),
                "d_fail": any(v.get("verdict") in FAILING_VERDICTS for v in cmp_draws),
                "pi": cmp_pi, "pi_surge": cmp_surge, "q_requested": cmp_q_requested},
        })
    return {
        "T": T, "units_walked": len(units), "not_authored": not_authored, "out": out,
        "judged": judged, "unknown_rows": unknown_rows, "c_applied": c_applied, "c_reason": c_reason,
        "edges_in_reading_snapshot": edges_of(cur) is not None, "drift": dict(sorted(drift.items())),
        "e2": e2, "e2_verdicts_unreadable": e2_verdicts_unreadable,
        "members_without_work_units": [x.date for x in snaps if not x.readable("work-units")],
        "later_edges_not_applied": later_edges_not_applied,
    }


# --- the table ---------------------------------------------------------------------

def rnd(x):
    if x is None or isinstance(x, (str, bool, int)):
        return x
    if isinstance(x, float):
        if math.isinf(x):
            return "inf" if x > 0 else "-inf"
        return round(x, 6)
    if isinstance(x, (list, tuple)):
        return [rnd(v) for v in x]
    if isinstance(x, dict):
        return {k: rnd(v) for k, v in x.items()}
    return x


def base_success(u, c_applied):
    return u["a"] and u["b"] and (u["c"] if c_applied else True) and not u["status_fail"]


def conditions_for(units, c_global):
    """Which of (c) and (d) one set of units can apply, and why not.

    (c) applies only where every unit's (c) door was read; (d) needs the
    coverage floor met and no sampled unit, or unit whose verdicts cannot be
    read, leaving `pi` unknown (section 6.3).
    """
    c_ok = c_global and not any(u["c_input_unknown"] for u in units)
    return c_ok, sum(1 for u in units if u["c_input_unknown"])


def d_state(units, floor_share, floor_n):
    meet_a = [u for u in units if u["a"]]
    sampled_a = [u for u in meet_a if u["sampled"]]
    coverage = len(sampled_a) / len(meet_a) if meet_a else None
    presence_only = coverage is None or coverage < floor_share or len(sampled_a) < floor_n
    d_unknown = any((u["sampled"] and u["pi"] is None) or u["d_input_unknown"] for u in units)
    return {"coverage": coverage, "meet_a": len(meet_a), "sampled_a": len(sampled_a),
            "presence_only": presence_only, "d_unknown": d_unknown,
            "apply_d": not presence_only and not d_unknown}


def cell(units, c_applied, apply_d, conf):
    N = len(units)
    A_units = [u for u in units if base_success(u, c_applied)]
    A = len(A_units)
    res = {"N": N, "A": A}
    if N == 0:
        return res
    if not apply_d:
        res.update(rate=A / N, interval=stats.wilson(A, N, conf), d="not applied")
        return res
    V = [u for u in A_units if u["sampled"]]
    if not V:
        res.update(rate=A / N, interval=stats.wilson(A, N, conf), d="not applied (no sampled unit)")
        return res
    w = [1.0 / u["pi"] for u in V]
    sw, sw2 = sum(w), sum(x * x for x in w)
    f = sum(wi for wi, u in zip(w, V) if u["d_fail"]) / sw
    n_eff = sw * sw / sw2
    half = 1 - (1 - conf) / 2
    i1 = stats.wilson(A, N, half)
    i2 = stats.wilson(n_eff * (1 - f), n_eff, half)
    surge_share = sum(wi for wi, u in zip(w, V) if u["pi_surge"]) / sw
    res.update(rate=(A / N) * (1 - f), interval=(i1[0] * i2[0], i1[1] * i2[1]), d="applied",
               f=f, V=len(V), n_eff=n_eff, surge_weight_share=surge_share,
               requested_first=requested_first(units), completion=completion(A_units, V))
    return res


NO_QUEUE = "UNKNOWN (no queue.jsonl in the snapshot)"


def completion(A_units, V):
    """Section 6.2's completion: the units in V, against those plus the units
    among A the reading snapshot's queue lists as selected (drawn, not yet
    verified). UNKNOWN when that read is absent, not whole, or its window
    starts after the earliest first_shipped_at among A."""
    marks = [u.get("q_completion", "absent") for u in A_units]
    if any(m == "absent" for m in marks):
        return NO_QUEUE
    unknown = sorted({m for m in marks if isinstance(m, str)})
    if unknown:
        return unknown[0]
    pending = sum(1 for u in A_units if not u["sampled"] and u["q_completion"] is True)
    return {"verified": len(V), "drawn_not_verified": pending, "share": len(V) / (len(V) + pending)}


def requested_first(units):
    """Section 6.2: the cell's units verified first through `requested`, and
    how many a snapshot taken before that verdict, whose queue read was whole,
    listed as selected; the draw of those with no such read is UNKNOWN."""
    marks = [u.get("q_requested") for u in units if u.get("q_requested") is not None]
    if any(m == "absent" for m in marks):
        return NO_QUEUE
    return {"units": len(marks), "listed_as_drawn": marks.count("listed"),
            "not_listed": marks.count("not_listed"), "draw_unknown": marks.count("unknown")}


def d_weights(units, cells, c_applied) -> dict:
    """Per (d)-applied cell, its A and the sum of 1/pi over its sampled successes."""
    out = {}
    for bk, c in cells.items():
        if c.get("d") == "applied":
            V = [u for u in units if u["bucket"] == bk and base_success(u, c_applied) and u["sampled"]]
            out[bk] = {"A": c["A"], "sum_w": sum(1 / u["pi"] for u in V)}
    return out


def horizon_rows(units, cells_d, c_applied):
    """Section 7's fit rows (log2 size, y, weight).

    Outside a (d)-applied cell every unit has weight 1. Inside one, a success
    that was sampled carries (1/pi) * A / sum(1/pi) with y read from (d), and
    an unsampled success weighs 0, so the cell's weighted success equals its
    headline rate times N.
    """
    weighted = []
    for u in units:
        y = 1 if base_success(u, c_applied) else 0
        w = 1.0
        info = cells_d.get(u["bucket"])
        if info and y == 1:
            if u["sampled"]:
                w = (1.0 / u["pi"]) * info["A"] / info["sum_w"]
                y = 0 if u["d_fail"] else 1
            else:
                w = 0.0
        weighted.append((math.log2(u["size"]), y, w))
    return weighted


def horizon(units, cells_d, c_applied, thresholds, rng):
    """H50/H80 for one cohort with a percentile bootstrap (section 7)."""
    conf = thresholds["intervals"]["confidence"]
    B = thresholds["intervals"]["bootstrap_resamples"]
    qs = thresholds["level"]["horizon_quantiles"]
    weighted = horizon_rows(units, cells_d, c_applied)
    max_size = max(u["size"] for u in units)

    def read(rows):
        fit = stats.firth_logistic(rows)
        if fit is None:
            return None
        b0, b1 = fit
        # Section 7 reads b1 >= 0 as no crossing. A fit on data with no size
        # effect returns a slope at round-off level (|b1| < 1e-12), which is
        # zero, not a falling curve; table.json states this tolerance.
        if b1 >= 0 or abs(b1) < SLOPE_ZERO:
            return {q: math.inf for q in qs}
        # Clamp the exponent: a crossing past 2^1000 phases is "> max" and one
        # below 2^-1000 is "< 1"; both read the same as the exact value would.
        return {q: 2.0 ** min(1000.0, max(-1000.0, (stats.logit(q) - b0) / b1)) for q in qs}

    def agg(sample):
        acc = Counter()
        for x, y, w in sample:
            acc[(x, y, w)] += 1
        return [(x, y, w * k) for (x, y, w), k in sorted(acc.items())]

    point = read(agg(weighted))
    draws = {q: [] for q in qs}
    failed = 0
    n = len(weighted)
    for _ in range(B):
        sample = [weighted[rng.randrange(n)] for _ in range(n)]
        r = read(agg(sample))
        if r is None:
            failed += 1
            continue
        for q in qs:
            draws[q].append(r[q])
    out = {}
    for q in qs:
        label = f"H{round(q * 100)}"
        entry = {"point": label_h(point[q] if point else None, max_size)}
        if failed:
            entry["interval"] = f"UNKNOWN ({failed} of {B} bootstrap fits failed)"
        else:
            vals = sorted(draws[q])
            lo_rank, hi_rank = bootstrap_ranks(B, conf)
            lo, hi = vals[lo_rank - 1], vals[hi_rank - 1]
            entry["interval"] = [label_h(lo, max_size), label_h(hi, max_size)]
        out[label] = entry
    return out


def bootstrap_ranks(B: int, conf: float) -> tuple[int, int]:
    """Section 7's percentile ranks (1-based), computed exactly: 50 and 1950 at 2000 and 0.95."""
    c = Fraction(str(conf))
    return math.ceil(B * (1 - c) / 2), math.ceil(B * (1 + c) / 2)


def label_h(value, max_size):
    if value is None:
        return "UNKNOWN (fit failed)"
    if math.isinf(value):
        return "no crossing"
    if value < 1:
        return "< 1 phase"
    if value > max_size:
        return f"> {max_size} phases"
    return round(value, 6)


def month_end(cohort: str) -> datetime:
    y, m = (int(x) for x in cohort.split("-"))
    return datetime(y + (m == 12), m % 12 + 1, 1, tzinfo=timezone.utc)


def tvd(p: dict, q: dict) -> float | None:
    np_, nq = sum(p.values()), sum(q.values())
    if not np_ or not nq:
        return None
    return 0.5 * sum(abs(p.get(k, 0) / np_ - q.get(k, 0) / nq) for k in BUCKETS)


def comparison_unit(u: dict) -> dict | None:
    """A judged unit as section 6.4's comparison reading reads it, or None when
    it has no comparison reading (no snapshot at or after authored_at + 42 days
    recorded it). Used here and by evidence condition 3 (replay/verdict.py)."""
    if u["cmp"] is None:
        return None
    v = dict(u)
    v.update(b=u["cmp"]["b"], c=u["cmp"]["c"], sampled=u["cmp"]["sampled"],
             d_fail=u["cmp"]["d_fail"], pi=u["cmp"]["pi"], pi_surge=u["cmp"]["pi_surge"],
             q_requested=u["cmp"]["q_requested"])
    if u["q_completion"] != "absent":
        # The reading snapshot's queue is read at the reading time, not
        # at authored_at + 42 days: it says nothing of the comparison.
        v["q_completion"] = "UNKNOWN (a comparison reading has no queue read at authored_at + 42 days)"
    return v


def comparison_readings(by_cohort, T, c_applied, thresholds) -> dict:
    """Section 6.4's comparison reading, for every cohort mature for comparison.

    A cohort is mature once the first snapshot at or after the end of its month
    plus 42 days exists (section 5), that is once the reading snapshot was
    taken at or after that time. Each consecutive pair of mature cohorts gets
    its size-shift distance, is void above `level.size_shift_tvd_max`, and is
    read on the conditions applied to both cohorts only (section 6.3): both
    cohorts' cells are recomputed under that common set.
    """
    conf = thresholds["intervals"]["confidence"]
    floor_share = thresholds["verification"]["coverage_floor_share"]
    floor_n = thresholds["verification"]["coverage_floor_min_verdicts"]
    mature = [c for c in sorted(by_cohort) if T >= month_end(c) + 42 * DAY]
    readings, cmp_units, cond = {}, {}, {}
    for cohort in mature:
        units, unknown = [], 0
        for u in by_cohort[cohort]:
            v = comparison_unit(u)
            if v is None:
                unknown += 1
                continue
            units.append(v)
        c_ok, _ = conditions_for(units, c_applied)
        ds = d_state(units, floor_share, floor_n)
        cmp_units[cohort] = units
        cond[cohort] = (c_ok, ds["apply_d"])
        readings[cohort] = {
            "units": len(units), "unknown_comparison_input": unknown,
            "conditions": ["a", "b"] + (["c"] if c_ok else []) + (["d"] if ds["apply_d"] else []) + ["status"],
            "coverage": ds["coverage"],
            "size_distribution": {bk: sum(1 for u in units if u["bucket"] == bk) for bk in BUCKETS},
            "cells": {bk: cell([u for u in units if u["bucket"] == bk], c_ok, ds["apply_d"], conf)
                      for bk in BUCKETS if any(u["bucket"] == bk for u in units)},
        }
    pairs = []
    limit = thresholds["level"]["size_shift_tvd_max"]
    for early, late in zip(mature, mature[1:]):
        d = tvd(readings[early]["size_distribution"], readings[late]["size_distribution"])
        c_both = cond[early][0] and cond[late][0]
        d_both = cond[early][1] and cond[late][1]
        common = ["a", "b"] + (["c"] if c_both else []) + (["d"] if d_both else []) + ["status"]
        cells = {k: {bk: cell([u for u in cmp_units[k] if u["bucket"] == bk], c_both, d_both, conf)
                     for bk in BUCKETS if any(u["bucket"] == bk for u in cmp_units[k])}
                 for k in (early, late)}
        pairs.append({"early": early, "late": late, "size_shift_tvd": d,
                      "void": d is None or d > limit, "conditions_used": common, "cells": cells})
    return {"mature_cohorts": mature, "readings": readings, "pairs": pairs,
            "note": None if mature else "no cohort mature for comparison"}


def intake_class(snaps: list[Snapshot], u: dict) -> str:
    """The unit's intake class (DEFINITIONS.md section 7), from the last snapshot at or before authored_at."""
    if not u["repos"]:
        return "no repository"
    before = [s for s in snaps if s.taken <= u["authored_at"]]
    if not before:
        return "unclassified (authored before the first snapshot)"
    s = before[-1]
    if not s.readable("intake"):
        return f"unclassified (intake {s.state('intake')} in snapshot {s.date})"
    by_repo = {}
    for r in s.rows("intake"):
        name = str(r.get("repo") or "")
        by_repo[name] = ((r.get("repo_intake") or {}).get("verdict") or "UNKNOWN")
        by_repo.setdefault(name.rsplit("/", 1)[-1], by_repo[name])
    readings = [by_repo.get(repo, by_repo.get(repo.rsplit("/", 1)[-1], "UNKNOWN")) for repo in u["repos"]]
    if "HOLD" in readings:
        # held vs drain-class needs the plan's earliest version from the plan
        # library, which no snapshot carries.
        return "unclassified (HOLD; the plan's earliest version is not in the snapshot)"
    if all(r == "LAUNCH" for r in readings):
        return "not held"
    return "unclassified (a declared repository read UNKNOWN)"


def build(snapshots_dir: Path, date: str, script_commit: str, pins: dict | None) -> dict:
    snaps = chain(snapshots_dir, date)
    cur = snaps[-1]
    thresholds = tomllib.loads((ROOT / "THRESHOLDS.toml").read_text(encoding="utf-8"))
    conf = thresholds["intervals"]["confidence"]
    j = judge(snaps, thresholds)
    c_applied = j["c_applied"]
    by_cohort = defaultdict(list)
    for u in j["judged"]:
        by_cohort[u["cohort"]].append(u)

    rng = random.Random(interval_seed(cur))
    cohorts = {}
    floor_share = thresholds["verification"]["coverage_floor_share"]
    floor_n = thresholds["verification"]["coverage_floor_min_verdicts"]
    cohort_apply = {}
    for cohort in sorted(by_cohort):
        units = by_cohort[cohort]
        c_ok, c_unknown_units = conditions_for(units, c_applied)
        ds = d_state(units, floor_share, floor_n)
        apply_d = ds["apply_d"]
        cohort_apply[cohort] = (c_ok, apply_d)
        cells = {}
        for bk in BUCKETS:
            cu = [u for u in units if u["bucket"] == bk]
            if not cu:
                continue
            cells[bk] = cell(cu, c_ok, apply_d, conf)
        cells_d = d_weights(units, cells, c_ok)
        cohorts[cohort] = {
            "units": len(units),
            "label": "(d) UNKNOWN" if ds["d_unknown"] else ("presence only" if ds["presence_only"] else "verified"),
            "conditions": ["a", "b"] + (["c"] if c_ok else []) + (["d"] if apply_d else []) + ["status"],
            "c_input_unreadable_units": c_unknown_units,
            "d_input_unreadable_units": sum(1 for u in units if u["d_input_unknown"]),
            "coverage": {"share": ds["coverage"], "sampled_units_meeting_a": ds["sampled_a"],
                         "units_meeting_a": ds["meet_a"]},
            "size_distribution": {bk: sum(1 for u in units if u["bucket"] == bk) for bk in BUCKETS},
            "cells": cells,
            "status_stand_in_units": sum(1 for u in units if u["stand_in"]),
            "requested_or_recheck_verdicts_beside": sum(u["other_verdicts"] for u in units),
            "horizon": horizon(units, cells_d, c_ok, thresholds, rng),
        }

    comparison = comparison_readings(by_cohort, j["T"], c_applied, thresholds)
    c_dropped = sorted(k for k, (c_ok, _d) in cohort_apply.items() if not c_ok) if c_applied else []
    applied = ["a", "b"] + (["c"] if c_applied and not c_dropped else []) + ["status"]
    out = j["out"]
    in_pop = len(j["judged"]) + sum(len(v) for v in out.values())

    def strata_cell(us, cohort):
        c_ok, apply_d = cohort_apply[cohort]
        return cell(us, c_ok, apply_d, conf)

    by_repo = defaultdict(lambda: defaultdict(list))
    for u in j["judged"]:
        for r in (u["repos"] or ["none"]):
            by_repo[r][u["cohort"]].append(u)
    strata_repo = {r: {c: strata_cell(us, c) for c, us in sorted(cs.items())}
                   for r, cs in sorted(by_repo.items())}
    multi = sum(1 for u in j["judged"] if len(u["repos"]) > 1)
    intake = {}
    for u in j["judged"]:
        intake.setdefault(intake_class(snaps, u), defaultdict(list))[u["cohort"]].append(u)
    strata_intake = {k: {c: strata_cell(us, c) for c, us in sorted(cs.items())}
                     for k, cs in sorted(intake.items())}

    # E2 (THRESHOLDS [validation]): success under (a) to (c) against survival.
    e2_units = j["e2"]
    e2_c = c_applied and all(u["c"] is not None for u in e2_units)
    tab = Counter((u["ab"] and (u["c"] if e2_c else True), u["survived"]) for u in e2_units)
    a_, b_, c_, d_ = tab[(True, True)], tab[(True, False)], tab[(False, True)], tab[(False, False)]
    p = stats.fisher_exact_greater(a_, b_, c_, d_) if e2_units else None
    alpha = thresholds["validation"]["success_survival_alpha"]
    e2 = {
        "window_first_shipped": list(E2_WINDOW), "reference_count": E2_REFERENCE,
        "units_found": len(e2_units),
        "note": None if len(e2_units) == E2_REFERENCE else
        "the report's 162 is its section 3.2 90-day count (142 survived, 20 refuted), a different "
        "population from the units with an authored_at first shipped in the window",
        "conditions": ["a", "b"] + (["c"] if e2_c else []),
        "verdicts_unreadable_units_left_out": j["e2_verdicts_unreadable"],
        "table": {"success_survived": a_, "success_not": b_, "failure_survived": c_, "failure_not": d_},
        "fisher_one_sided_p": p,
        "flag": "UNKNOWN (no unit)" if p is None else ("validated" if p <= alpha else "presence only"),
    }

    # Guards (section 7), pooled over the judged units: the snapshot's guard
    # sources are not split by cohort, so each is labelled as pooled.
    land_times = sorted(t for u in j["judged"] for t in u["lands"])
    red_guard = f"UNKNOWN (red-main {cur.state('red-main')})"
    if cur.readable("red-main") and land_times:
        lo_t, hi_t = land_times[0], land_times[-1]
        eps = [r for r in cur.rows("red-main") if r.get("first_seen_at") and lo_t <= ts(r["first_seen_at"]) <= hi_t]
        attributed = sum(1 for r in eps if r.get("traced_lands"))
        red_guard = {"pooled": True, "window": [iso(lo_t), iso(hi_t)], "episodes": len(eps),
                     "lands": len(land_times), "per_100_lands": 100.0 * len(eps) / len(land_times),
                     "ambiguous_attribution_share": (1 - attributed / len(eps)) if eps else None}
    slot_guard = f"UNKNOWN (slot-hours {cur.state('slot-hours')})"
    successes = sum(1 for u in j["judged"] if base_success(u, cohort_apply[u["cohort"]][0]))
    if cur.readable("slot-hours") and successes:
        doc = cur.rows("slot-hours")[0]
        groups = doc.get("groups", [])
        if any(g.get("slot_hours") is None for g in groups):
            slot_guard = "UNKNOWN (a slot-hours group has no reading)"
        else:
            total = sum(g["slot_hours"] for g in groups)
            slot_guard = {"pooled": True, "as_of": doc.get("as_of"), "slot_hours_total": total,
                          "successful_units": successes, "per_successful_unit": total / successes,
                          "note": "the file's total over every work type and its own window, not per cohort"}
    guards = {
        "revert_probe_per_100_lands": f"UNKNOWN (reverts {cur.state('reverts')})",
        "red_main_episodes": red_guard,
        "candidate_ci_minutes_per_land": "UNKNOWN (no door in the snapshot)",
        "slot_hours_per_successful_unit": slot_guard,
        "tokens_per_land": "UNKNOWN (no door serves them)",
        "changed_lines_per_land": "UNKNOWN (the snapshot carries no additions or deletions per land)",
    }
    pins = pins or {"state": "pin UNKNOWN", "reasons": ["pin check not run"]}
    snap_tenant = (cur.manifest.get("credential") or {}).get("tenant_id")
    population_tenant = {
        "snapshot_tenant": snap_tenant, "owner_tenant": pins.get("owner_tenant"),
        "state": "proven" if snap_tenant and snap_tenant == pins.get("owner_tenant") else "UNKNOWN",
    }
    if population_tenant["state"] != "proven":
        withheld = ("UNKNOWN: the snapshot's tenant is not the tenant pins.json proves owns "
                    "qontinui/qontinui-dev-notes (DEFINITIONS.md section 3)")
        cohorts, comparison = {"withheld": withheld}, {"withheld": withheld}
    return {
        "schema": SCHEMA,
        "provenance": {
            "script_commit": script_commit,
            "python": platform.python_version(),
            "snapshot": cur.date, "manifest_sha256": cur.manifest_sha256,
            "chain": [{"date": s.date, "manifest_sha256": s.manifest_sha256} for s in snaps],
            "snapshot_state": cur.manifest.get("state"),
            "chain_members_without_work_units": j["members_without_work_units"],
            "membership_note": None if not j["members_without_work_units"] else
            "membership, size and cohort froze from a later snapshot for units first seen in these members",
            "thresholds_sha256": hashlib.sha256((ROOT / "THRESHOLDS.toml").read_bytes()).hexdigest(),
            "definitions_sha256": hashlib.sha256((ROOT / "DEFINITIONS.md").read_bytes()).hexdigest(),
            "pins": pins,
        },
        "reading_time": iso(j["T"]),
        "title": "task horizon, touch UNKNOWN",
        "headline_conditions": applied,
        "conditions": {
            "a": "applied", "b": "applied",
            "c": (f"not applied: {j['c_reason']}" if not c_applied else
                  "applied" if not c_dropped else
                  f"per cohort: dropped where a unit's (c) door cannot be read ({', '.join(c_dropped)})"),
            "d": "per cohort (see each cohort's label)",
            "successor": "read from each unit's status snapshot's edges"
            if j["edges_in_reading_snapshot"]
            else "UNKNOWN where the unit's status snapshot recorded no edges: that ended unit's outcome is UNKNOWN",
            "later_edges_published_not_applied": j["later_edges_not_applied"],
            "no_crossing_rule": f"b1 >= 0, or |b1| < {SLOPE_ZERO} (round-off zero)",
        },
        "inputs": {name: cur.state(name) for name in sorted(cur.manifest.get("files", {}))},
        "reconciliation": {
            "units_walked": j["units_walked"], "report_walk_2026_12_07": REPORT_WALK,
            "without_authored_at": j["not_authored"], "in_population": in_pop,
            "judged": len(j["judged"]),
            "out": {k: len(v) for k, v in out.items()},
            "difference_from_report_walk": j["units_walked"] - REPORT_WALK,
        },
        "population_tenant": population_tenant,
        "cohorts": cohorts,
        "comparison": comparison,
        "drift": j["drift"],
        "failures_with_no_recorded_successor": sum(1 for u in j["judged"] if u["status_fail"]),
        "strata": {"by_repository": strata_repo, "multi_repository_units": multi,
                   "by_intake_class": strata_intake},
        "h_build": "UNKNOWN (the snapshot's h-build source reads UNKNOWN)",
        "operator_touch": ("a separate series, never a denominator (plan Phase 8): published as ledgers/horizon/"
                           f"touch/{cur.date}.json, with its coverage per source and the 7-error check, only when "
                           "STATUS.md carries this week's touch: line"),
        "guards": guards,
        "validation": {"e2_success_vs_survival": e2},
        "out_lists": {k: v for k, v in out.items()},
        "unknown_units": j["unknown_rows"],
    }


def render_md(t: dict) -> str:
    p = t["provenance"]
    lines = [
        f"# Factory horizon table — snapshot {p['snapshot']}",
        "",
        f"**{t['title']}.** script `{p['script_commit']}`, manifest `{p['manifest_sha256']}`, "
        f"pins: {p['pins']['state']}. Reading time {t['reading_time']}.",
        "",
        f"Conditions applied in the headline: {', '.join(t['headline_conditions'])}. "
        f"(c): {t['conditions']['c']}. Successor: {t['conditions']['successor']}.",
        "",
        "## Reconciliation",
        "",
    ]
    r = t["reconciliation"]
    lines += [f"- units walked: {r['units_walked']} (report walk 2026-12-07: {r['report_walk_2026_12_07']}; "
              f"difference {r['difference_from_report_walk']})",
              f"- without authored_at: {r['without_authored_at']}",
              f"- in population: {r['in_population']}, judged: {r['judged']}"]
    lines += [f"- out, {k}: {v}" for k, v in r["out"].items()]
    pt = t["population_tenant"]
    lines += ["", f"Population tenant: {pt['state']} (snapshot {pt['snapshot_tenant']}, owner {pt['owner_tenant']}).",
              f"Drift (published, not applied): {t['drift']}.",
              f"Failures with no recorded successor: {t['failures_with_no_recorded_successor']}."]
    if "withheld" in t["cohorts"]:
        lines += ["", f"**Headline withheld.** {t['cohorts']['withheld']}"]
        return "\n".join(lines) + "\n"
    lines += ["", "## Headline: success rate per size bucket per cohort", "",
              "| cohort | label | coverage | " + " | ".join(BUCKETS) + " | H50 | H80 |",
              "|---|---|---|" + "---|" * len(BUCKETS) + "---|---|"]
    for cohort, c in t["cohorts"].items():
        cov = c["coverage"]["share"]
        cols = []
        for bk in BUCKETS:
            cl = c["cells"].get(bk)
            if not cl:
                cols.append("–")
            elif cl["N"] == 0:
                cols.append("0")
            else:
                lo, hi = cl["interval"]
                cols.append(f"{cl['rate']:.2f} [{lo:.2f}, {hi:.2f}] n={cl['N']}")
        h = c["horizon"]
        lines.append(f"| {cohort} | {c['label']} | {'UNKNOWN' if cov is None else f'{cov:.3f}'} | "
                     + " | ".join(cols) + f" | {fmt_h(h['H50'])} | {fmt_h(h['H80'])} |")
    cmpr = t["comparison"]
    lines += ["", "## Comparison reading (section 6.4)", "",
              f"Mature for comparison: {', '.join(cmpr['mature_cohorts']) or 'none'}."]
    for pair in cmpr["pairs"]:
        lines.append(f"- {pair['early']} vs {pair['late']}: size-shift TVD {pair['size_shift_tvd']}, "
                     f"{'void' if pair['void'] else 'comparable'} on {', '.join(pair['conditions_used'])}")
    e2 = t["validation"]["e2_success_vs_survival"]
    lines += ["", "## Validation (report section 6.1 E2)", "",
              f"- units with a lane draw, first shipped in {e2['window_first_shipped'][0]} to "
              f"{e2['window_first_shipped'][1]}: {e2['units_found']} (reference {e2['reference_count']})",
              f"- table: {e2['table']}", f"- one-sided Fisher p: {e2['fisher_one_sided_p']}",
              f"- flag: {e2['flag']}"]
    lines += ["", "## Beside the headline", "", f"- H-build: {t['h_build']}",
              f"- operator touch: {t['operator_touch']}"]
    lines += [f"- {k}: {v}" for k, v in t["guards"].items()]
    lines += ["", f"## Units whose outcome is UNKNOWN ({len(t['unknown_units'])})", "",
              "Each is listed in `table.json` `unknown_units` with the inputs that could not be read."]
    counts = Counter(i for u in t["unknown_units"] for i in u["inputs"])
    lines += [f"- {k}: {v}" for k, v in sorted(counts.items())]
    return "\n".join(lines) + "\n"


def fmt_h(h):
    pt, iv = h["point"], h["interval"]
    if isinstance(iv, list):
        return f"{pt} [{iv[0]}, {iv[1]}]"
    return f"{pt} ({iv})"


def dumps(table: dict) -> str:
    return json.dumps(rnd(table), sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("snapshots_dir", type=Path, help="qontinui-dev-notes ledgers/horizon/snapshots")
    ap.add_argument("date", help="the reading snapshot's directory name, YYYY-MM-DD")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--script-commit", required=True,
                    help="this repository's commit (40 hex); the weekly runner passes git rev-parse HEAD")
    ap.add_argument("--pins", type=Path, help="pins/ratified.py --json output")
    args = ap.parse_args(argv)
    pins = json.loads(args.pins.read_text(encoding="utf-8")) if args.pins else None
    table = build(args.snapshots_dir, args.date, args.script_commit, pins)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "table.json").write_text(dumps(table), encoding="utf-8")
    (args.out / "table.md").write_text(render_md(rnd(table)), encoding="utf-8")
    print(f"wrote {args.out / 'table.json'} and {args.out / 'table.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
