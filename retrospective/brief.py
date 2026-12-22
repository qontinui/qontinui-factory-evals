"""The brief-version retrospective, with its placebo.

Plan 2026-12-07-nothing-measures-whether-the-factory-improves-its-own-ability-to-improve, Phase 9; the design report's
section 6.2 P2. One question: do later-state outcomes of `/next-move` rows move with the dates its brief changed, more
than they move with fake dates? If not, no field credit assignment is built on this fleet's data.

    python -m retrospective.brief check    --snapshot <dir> --owed <owed.jsonl>
    python -m retrospective.brief register --out <dir>
    python -m retrospective.brief confirm  --registration <finding.json>
    python -m retrospective.brief run      --snapshot <dir> --owed <owed.jsonl> --registration <finding.json> \\
        --round <round.json> --dev-notes <checkout> --script-commit <sha> --out <dir>

THE PREDICTION is `brief-version.prediction.json` beside this file: every parameter of the analysis, and the sha256 of
every input and of every module of this repository the result depends on, with poetry.lock for the rest. This script takes its parameters from there and
from THRESHOLDS.toml `[placebo]`, and nowhere else. Its own sha256 is what the registration carries.

THE ORDER (SEAL.md sections 2, 3 and 6).
 1. The prediction and this script land on `main`.
 2. `register` writes the title and body of the retrospective registration, naming a drand round at least 24 hours
    ahead. The body is posted as a coord finding (topic `factory-horizon`, kind `status`), read back by id, and mirrored
    to qontinui-dev-notes with `seal.registrations.mirror_files`. BEFORE it is mirrored, `confirm` must accept the
    by-id answer: a registration posted too late for its round is void, and a void one that was mirrored first would
    still be the earliest, so no later one of this prediction could count.
 3. Once the round is published, `run` refuses unless: the finding's body is a retrospective registration carrying this
    prediction's sha256; its round is not before the earliest its `created_at` allows; the round verifies under the
    pinned chain; every pin matches; and dev-notes' history shows this registration mirrored, with the same body, in a
    commit dated before the round, as the EARLIEST one of this prediction. Only that one counts: a second registration
    would be a second seed to choose from. Then it derives the seed and computes.
    `check` and `retrospective/design.py` compute the flags in memory to count the rows a signal can evaluate; they
    print and use those counts only, never a flag or a rate.
 4. The outputs' sha256 go into a closing registration.
The NIST fallback (SEAL.md section 4) is not implemented here: if the round is still unreadable 24 hours after its
time, wait for drand. An outage that recovers spends nothing.

THE UNIVERSE. Each intervention chain of the pinned snapshot is read at its OPENING row: the earliest row of the chain,
from its `history`, that a `next-move/` brief wrote live. A chain is in when that row was observed in the analysis
window, which ends at least seven days before the snapshot, so every row has its whole later window. Later rows of the
chain (a label, a correction, an overlord audit) are judgments made afterwards: reading the newest one instead would
drop or re-date rows by what happened to them later.

THE JOIN. The window is cut at the change days: the UTC days on which a commit that changed the brief's version string
landed on qontinui-claude-config `main`. A row belongs to the segment its own observed day falls in, so this is
intent-to-treat from the land, and the same function serves real and fake dates. The version a row names is not used:
it exists only for real changes, so a fake date could not be joined the same way.

THE SIGNALS. A LATER row is the opening row of another chain on the same session, observed within the next 7 days. Each
signal reads True, False, or None (not evaluated, in no denominator):
  regrade-class-flip  among rows whose blocker a later row re-read: a re-reading gave another stop class. A later row
                      re-reads a blocker when its own evidence.blocker_key is the same key (the stop was still on it),
                      or its evidence.regrade_of names that key (the stop had moved off it). Keys `obligation-*` are
                      left out: such a re-grade reads a dead gate, and its class is set by rule. Class U is "could not
                      be read", so a U row is not evaluated and a U re-reading is not a reading. The brief asks for a key
                      on A and B stops, so few E rows carry one: nearly every row read here is an A or a B.
  repeat-nudge        among nudges: a later row is a nudge too.
  stranded-owed       among rows the stranded-owed file reads `stranded` or `clear`: it reads `stranded`. A row it
                      reads `unknown` is not evaluated, never "not stranded". That file lists what the chain's NEWEST
                      row owed, so this one signal does not read the opening row alone.

THE STATISTIC. Per signal, with n_s rows and k_s flags in segment s and the pooled rate r = K/N:
    Q = sum_s n_s (k_s/n_s - r)^2 / (r (1 - r))
T is the sum of Q over the signals whose pooled rate is neither 0 nor 1. Exact rational arithmetic, so ties are ties.

THE PLACEBO. THRESHOLDS.toml `[placebo]`: `draws` sets of fake change days from the seed's `retrospective` stream, each
as many days as there are real change days, sampled from the window's days on which no version changed.
    p = (1 + draws with T at least the real T) / (1 + draws)
The placebo passes when p <= nominal_rate.

THE CALIBRATION. That rank alone is too generous here. The real days are 25 of 66, so the fake sets all draw from the 41
others: they overlap one another and never the real days, and the real T is not exchangeable with theirs. With no
effect planted, the design simulation (retrospective/design.py) passes far more often than nominal_rate. So the
decision also needs a second p, from the same comparison on outcomes whose link to the days is broken. The measure is
    G = (T - mean of the draws' T) / (standard deviation of the draws' T)
and each of `calibration.shifts` shifts rotates every signal's flags along its rows in time order by a random offset
(the seed's `retrospective:shift` stream), which keeps their serial correlation, and reads G again.
    calibrated p = (1 + shifts with G at least the real G) / (1 + shifts)
It only withholds: it never turns a failed placebo into a pass.

THE MINIMUM EFFECT. For at least one signal, the between-segment standard deviation of the flag rate,
sqrt(sum_s n_s (k_s/n_s - r)^2 / N), exceeds the median of the same number over the draws by `minimum_effect.value`.

Tips are not read here, and no tip rate enters. Standard library and this repository only; `run` makes no network call
and reads no clock.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import statistics
import subprocess
import sys
import time
from collections.abc import Callable, Iterable, Sequence
from fractions import Fraction
from pathlib import Path

from labels import recall
from seal import drand, registrations, seed as seal_seed
from seal.errors import SealError
from seal.params import load_seal_params, load_thresholds

SCHEMA = "horizon-retrospective/1"
PREDICTION_SCHEMA = "horizon-retrospective-prediction/1"
ROOT = Path(__file__).resolve().parent.parent
PREDICTION = Path(__file__).resolve().parent / "brief-version.prediction.json"
CLASSES = ("A", "B", "E")
FAR = dt.datetime.max.replace(tzinfo=dt.timezone.utc)
TIE = 1e-9  # G is a float: a shift this close below the real one counts as at least it
Row = dict
Point = tuple[int, bool]  # (day index in the window, flagged)


class RetrospectiveError(Exception):
    """The analysis may not run: the message says why."""


# --- the prediction -------------------------------------------------------------------------------------------

def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_prediction(path: Path = PREDICTION) -> tuple[dict, str]:
    """(the prediction, the sha256 of its bytes)."""
    raw = path.read_bytes()
    doc = json.loads(raw)
    if doc.get("schema") != PREDICTION_SCHEMA:
        raise RetrospectiveError(f"{path} is not a {PREDICTION_SCHEMA} document")
    return doc, sha256_bytes(raw)


def check_pins(prediction: dict, snapshot: Path, owed: Path, root: Path = ROOT) -> list[str]:
    """Every pin that does not match, as text. Empty means they all do."""
    pins = prediction["pins"]
    wanted = [(root / name, digest) for name, digest in sorted(pins["files"].items())]
    wanted += [(snapshot / "manifest.json", pins["snapshot"]["manifest_sha256"]),
               (snapshot / "interventions.jsonl.gz", pins["snapshot"]["interventions_gz_sha256"]),
               (owed, pins["owed_sha256"])]
    problems = []
    for path, digest in wanted:
        got = sha256_bytes(path.read_bytes()) if path.is_file() else "missing"
        if got != digest:
            problems.append(f"{path}: {got}, the prediction pins {digest}")
    return problems


class Window:
    """The analysis window as day indexes, with its real change days and the days a fake one may take."""

    def __init__(self, prediction: dict):
        w = prediction["analysis_window"]
        self.start = dt.date.fromisoformat(w["first_day"])
        self.days = (dt.date.fromisoformat(w["last_day"]) - self.start).days + 1
        self.changes = sorted({self.index(dt.date.fromisoformat(c["landed_day"])) for c in prediction["changes"]})
        # Day 0 opens the first segment, so a change on it would cut nothing.
        if not self.changes or self.changes[0] < 1 or self.changes[-1] >= self.days:
            raise RetrospectiveError("a change day is outside the analysis window, or on its first day")
        self.candidates = [d for d in range(1, self.days) if d not in set(self.changes)]
        if len(self.candidates) < len(self.changes):
            raise RetrospectiveError("fewer change-free days than change days: no fake set can be drawn")

    def index(self, day: dt.date) -> int:
        return (day - self.start).days

    def date(self, index: int) -> str:
        return (self.start + dt.timedelta(days=index)).isoformat()


# --- the join and the signals ---------------------------------------------------------------------------------

def opening_row(chain: Row) -> Row | None:
    """The chain's earliest live `next-move/` row, alone (no history), or None when it has none."""
    states = [s for s in [*(chain.get("history") or []), chain] if isinstance(s, dict) and s.get("mode") == "live"
              and str(s.get("brief_version") or "").startswith("next-move/") and recall.ts(s.get("observed_at"))]
    if not states:
        return None
    # A correction keeps the observed_at of the row it corrects, so the time it was recorded breaks the tie.
    first = min(states, key=lambda s: (recall.ts(s["observed_at"]), recall.ts(s.get("recorded_at")) or FAR,
                                       str(s.get("id"))))
    return {**first, "intervention_id": recall.chain_key(chain), "history": []}


def blocker_key(evidence: object) -> str | None:
    """The blocker a row's evidence, or its `regrade_of`, names; None for an obligation gate's key."""
    key = evidence.get("blocker_key") if isinstance(evidence, dict) else None
    return key if isinstance(key, str) and key and not key.startswith("obligation-") else None


def rereads(row: Row, key: str) -> bool:
    evidence = row.get("evidence")
    return isinstance(evidence, dict) and key in (blocker_key(evidence), blocker_key(evidence.get("regrade_of")))


def regrade_class_flip(row: Row, ledger: recall.Ledger) -> bool | None:
    key = blocker_key(row.get("evidence"))
    if key is None or row.get("stop_class") not in CLASSES:
        return None
    read = [s["stop_class"] for s in ledger.later(row) if rereads(s, key) and s.get("stop_class") in CLASSES]
    return any(c != row["stop_class"] for c in read) if read else None


def repeat_nudge(row: Row, ledger: recall.Ledger) -> bool | None:
    if row.get("verb") != "nudge" or not row.get("claude_code_session_id"):
        return None
    return any(s.get("verb") == "nudge" for s in ledger.later(row))


def stranded_owed(row: Row, ledger: recall.Ledger) -> bool | None:
    entry = (ledger.owed or {}).get(recall.chain_key(row))
    if not isinstance(entry, dict) or entry.get("in_scope") is not True:
        return None
    return {"stranded": True, "clear": False}.get(entry.get("row_verdict"))


SIGNALS: dict[str, Callable[[Row, recall.Ledger], bool | None]] = {
    "regrade-class-flip": regrade_class_flip,
    "repeat-nudge": repeat_nudge,
    "stranded-owed": stranded_owed,
}


def universe(openings: Iterable[Row], window: Window) -> list[tuple[int, Row]]:
    """(day index, row) of every opening row in the window, in time order."""
    out = []
    for row in openings:
        when = recall.ts(row["observed_at"])
        day = window.index(when.astimezone(dt.timezone.utc).date())
        if 0 <= day < window.days:
            out.append((when, recall.chain_key(row), day, row))
    return [(day, row) for _, _, day, row in sorted(out, key=lambda x: x[:2])]


def points(rows: list[tuple[int, Row]], ledger: recall.Ledger) -> dict[str, list[Point]]:
    """Per signal, the evaluated rows as (day, flagged)."""
    out: dict[str, list[Point]] = {}
    for name, fn in SIGNALS.items():
        read = ((day, fn(row, ledger)) for day, row in rows)
        out[name] = [(day, flag) for day, flag in read if flag is not None]
    return out


# --- the statistic --------------------------------------------------------------------------------------------

class Series:
    """One signal's evaluated rows, summed so any set of cut days is read quickly."""

    def __init__(self, pts: Sequence[Point], days: int):
        n, k = [0] * days, [0] * days
        for day, flag in pts:
            n[day] += 1
            k[day] += flag
        self.n, self.k = [0], [0]
        for a, b in zip(n, k):
            self.n.append(self.n[-1] + a)
            self.k.append(self.k[-1] + b)
        self.N, self.K, self.days = self.n[-1], self.k[-1], days
        self.evaluable = 0 < self.K < self.N

    def segments(self, cuts: Sequence[int]) -> list[tuple[int, int]]:
        """(rows, flags) of each segment the cut days open, the first starting on day 0."""
        edges = [0, *sorted(cuts), self.days]
        return [(self.n[b] - self.n[a], self.k[b] - self.k[a]) for a, b in zip(edges, edges[1:])]

    def read(self, cuts: Sequence[int], number: Callable = Fraction) -> tuple:
        """(Q, non-empty segments). Q is 0 for a signal that cannot vary."""
        filled = [(n, k) for n, k in self.segments(cuts) if n]
        if not self.evaluable:
            return number(0), len(filled)
        between = sum((number(k * k) / n for n, k in filled), number(0)) - number(self.K * self.K) / self.N
        return between * self.N * self.N / (self.K * (self.N - self.K)), len(filled)

    def between_sd(self, q) -> float:
        """The between-segment standard deviation of the flag rate, in rate units."""
        if not self.evaluable:
            return 0.0
        r = self.K / self.N
        return math.sqrt(max(0.0, float(q)) / self.N * r * (1 - r))


def chi2_sf(x: float, df: int) -> float:
    """P(chi-square with df degrees of freedom >= x), by the closed forms for whole df."""
    if df <= 0:
        return 1.0
    if x <= 0:
        return 1.0
    half = x / 2
    if df % 2 == 0:
        term, total, start = math.exp(-half), math.exp(-half), 1
        for i in range(start, df // 2):
            term *= half / i
            total += term
        return min(1.0, total)
    total = math.erfc(math.sqrt(half))
    term = math.exp(-half) * math.sqrt(half) / math.gamma(1.5)
    for i in range(1, (df - 1) // 2 + 1):
        total += term
        term *= half / (i + 0.5)
    return min(1.0, total)


def reading(series: dict[str, Series], cuts: Sequence[int], number: Callable = Fraction) -> dict:
    """T and each signal's Q, filled segments and between-segment sd, at one set of cut days."""
    per, total, df = {}, number(0), 0
    for name, s in series.items():
        q, filled = s.read(cuts, number)
        per[name] = {"q": q, "filled": filled, "sd": s.between_sd(q)}
        if s.evaluable:
            total += q
            df += filled - 1
    return {"T": total, "df": df, "signals": per}


def rank_p(real, draws: Sequence) -> tuple[int, float]:
    """(draws at least as large as the real one, p)."""
    hits = sum(1 for t in draws if t >= real)
    return hits, (1 + hits) / (1 + len(draws))


def gap(real: float, draws: Sequence[float]) -> float:
    """G: how far the real T lies above the draws' mean, in their standard deviations."""
    spread = statistics.stdev(draws)
    return (real - statistics.fmean(draws)) / spread if spread > 0 else 0.0


def calibrate(pts: dict[str, list[Point]], cut_sets: Sequence[Sequence[int]], days: int, shifts: int,
              stream: seal_seed.Stream) -> tuple[float, int, float]:
    """(the real G, shifts with a G at least as large, calibrated p). `cut_sets[0]` holds the real change days."""
    def g(series: dict[str, Series]) -> float:
        real, *draws = (reading(series, cuts, float)["T"] for cuts in cut_sets)
        return gap(real, draws)

    real = g({name: Series(p, days) for name, p in pts.items()})
    hits = 0
    for _ in range(shifts):
        rotated = {}
        for name, p in pts.items():
            by = stream.randbelow(len(p)) if p else 0
            flags = [flag for _, flag in p]
            rotated[name] = Series([(day, flag) for (day, _), flag in zip(p, flags[-by:] + flags[:-by])], days)
        hits += g(rotated) >= real - TIE
    return real, hits, (1 + hits) / (1 + shifts)


def decide(p: float | None, calibrated: float | None, nominal: float, excess: dict[str, float],
           minimum: float) -> dict:
    """The registered decision, from both p values and the excess between-segment sd of each evaluable signal."""
    if p is None or calibrated is None:
        return {"verdict": "unknown", "placebo_passes": None, "calibration_passes": None, "minimum_effect_met": None,
                "field_credit_assignment": "not built: the test could not be read"}
    passes, calibrates, met = p <= nominal, calibrated <= nominal, any(x >= minimum for x in excess.values())
    verdict = ("placebo-failed" if not passes else "calibration-failed" if not calibrates
               else "effect" if met else "below-minimum-effect")
    return {"verdict": verdict, "placebo_passes": passes, "calibration_passes": calibrates, "minimum_effect_met": met,
            "field_credit_assignment": "allowed" if verdict == "effect" else "not built"}


def analyse(prediction: dict, thresholds: dict, rows: list[tuple[int, Row]], ledger: recall.Ledger,
            seed_hex: str) -> dict:
    """The whole result from the seed: pure, so the same inputs give the same document."""
    window = Window(prediction)
    placebo = thresholds["placebo"]
    if placebo["test"] != "placebo_rank" or placebo["fake_dates_exclude_real_change_days"] is not True:
        raise RetrospectiveError("THRESHOLDS.toml [placebo] asks for another test than this script computes")
    nominal, minimum = placebo["nominal_rate"], prediction["minimum_effect"]["value"]
    pts = points(rows, ledger)
    series = {name: Series(p, window.days) for name, p in pts.items()}
    real = reading(series, window.changes)
    stream = seal_seed.stream(seed_hex, "retrospective")
    fake_sets = [stream.sample(window.candidates, len(window.changes)) for _ in range(placebo["draws"])]
    fakes = [reading(series, cuts) for cuts in fake_sets]
    evaluable = [name for name, s in series.items() if s.evaluable]
    hits, p = rank_p(real["T"], [f["T"] for f in fakes]) if evaluable else (None, None)
    shifts = prediction["calibration"]["shifts"]
    real_gap, shift_hits, calibrated = calibrate(
        pts, [window.changes, *fake_sets], window.days, shifts,
        seal_seed.stream(seed_hex, "retrospective:shift")) if evaluable else (None, None, None)
    signals, excess = {}, {}
    edges = [0, *window.changes, window.days]
    for name, s in series.items():
        mine, theirs = real["signals"][name], [f["signals"][name] for f in fakes]
        median = statistics.median(t["sd"] for t in theirs)
        if s.evaluable:
            excess[name] = mine["sd"] - median
        signals[name] = {
            "evaluated": s.N, "flagged": s.K, "rate": s.K / s.N if s.N else None, "evaluable": s.evaluable,
            "q": float(mine["q"]), "filled_segments": mine["filled"], "between_sd": mine["sd"],
            "placebo_between_sd_median": median, "excess_sd": excess.get(name),
            "exploratory_p": rank_p(mine["q"], [t["q"] for t in theirs])[1] if s.evaluable else None,
            "segments": [{"from": window.date(a), "to": window.date(b - 1), "n": n, "k": k}
                         for (a, b), (n, k) in zip(zip(edges, edges[1:]), s.segments(window.changes))],
        }
    ts = sorted(float(f["T"]) for f in fakes)
    return {
        "universe": len(rows), "window": prediction["analysis_window"], "changes": len(prediction["changes"]),
        "change_days": [window.date(d) for d in window.changes], "signals": signals,
        "T": float(real["T"]), "p": p, "nominal_rate": nominal, "minimum_effect": minimum,
        "placebo": {
            "draws": len(fakes), "at_least_real": hits, "T": [float(f["T"]) for f in fakes],
            "T_min": ts[0], "T_median": statistics.median(ts), "T_max": ts[-1],
            "days_sha256": sha256_bytes(json.dumps(fake_sets).encode("ascii")),
            "own_test_reject_share": sum(chi2_sf(float(f["T"]), f["df"]) <= nominal for f in fakes) / len(fakes),
            "own_test_note": "share of fake sets a chi-square test alone would call an effect; a diagnostic, no cutoff",
        },
        "calibration": {"shifts": shifts, "G": real_gap, "at_least_real": shift_hits, "p": calibrated},
        "decision": decide(p, calibrated, nominal, excess, minimum),
    }


# --- the registration and the round ---------------------------------------------------------------------------

def finding_row(answer: object) -> dict:
    """The one finding of coord's whole by-id answer. A bare row is refused: it cannot say it was superseded."""
    if not isinstance(answer, dict) or not {"findings", "finding_id_applied", "superseded_by"} <= set(answer):
        raise RetrospectiveError("the registration file is not coord's whole by-id answer")
    if answer["superseded_by"]:
        raise RetrospectiveError(f"the registration is superseded by {answer['superseded_by']}")
    rows = answer["findings"]
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        raise RetrospectiveError("the registration read did not return exactly one finding")
    doc = rows[0]
    if doc.get("finding_id") != answer["finding_id_applied"]:
        raise RetrospectiveError("the finding returned is not the one asked for")
    missing = [k for k in ("finding_id", "body", "created_at") if not isinstance(doc.get(k), str)]
    if missing:
        raise RetrospectiveError(f"the registration finding carries no {missing}")
    return doc


def sound_registration(finding: dict, prediction_sha256: str, params: dict) -> dict:
    """The parsed registration, or a refusal: SEAL.md sections 3 and 7."""
    try:
        reg = registrations.parse(finding["body"])
    except registrations.RegistrationError as exc:
        raise RetrospectiveError(f"the finding is not a registration ({exc})") from None
    if reg["kind"] != "retrospective":
        raise RetrospectiveError(f"the finding is a {reg['kind']} registration, not a retrospective")
    if reg["prediction_sha256"] != prediction_sha256:
        raise RetrospectiveError("the registration carries another prediction's sha256")
    created = registrations.parse_time(finding["created_at"])
    voids = registrations.validate(reg, registrations.Context(created_at=created, params=params))
    if voids:
        raise RetrospectiveError("the registration is void: " + "; ".join(voids))
    return reg


def verified_seed(finding: dict, round_json: object, prediction_sha256: str, params: dict) -> tuple[str, dict]:
    """(the seed, what was checked), or a refusal: SEAL.md sections 3, 5 and 7."""
    reg = sound_registration(finding, prediction_sha256, params)
    if not isinstance(round_json, dict):
        raise RetrospectiveError("the round file is not a JSON object")
    try:
        drand.verify_round(round_json, reg["round"], params)
    except SealError as exc:
        raise RetrospectiveError(f"the round does not verify ({exc})") from None
    seed = seal_seed.derive_seed(bytes.fromhex(round_json["signature"]), [], finding["finding_id"])
    return seed, {"registration": finding["finding_id"], "created_at": finding["created_at"],
                  "body_sha256": registrations.body_sha256(finding["body"]), "round": reg["round"],
                  "signature": round_json["signature"], "seed": seed}


def check_mirror(finding: dict, mirror: registrations.DevNotesMirror, prediction_sha256: str,
                 committed_at: Callable[[str], int], round_time: int) -> str:
    """The commit that first mirrored this registration, or a refusal (SEAL.md sections 2 and 7)."""
    first = mirror.first(finding["finding_id"])
    if first is None:
        raise RetrospectiveError("the registration was never mirrored to dev-notes")
    if first["sha256"] != registrations.body_sha256(finding["body"]):
        raise RetrospectiveError("the finding's body is not the one its mirror line was committed with")
    for other in mirror.ids("retrospective"):
        if other == finding["finding_id"]:
            break
        body = mirror.body(other)
        if body is None or registrations.parse(body).get("prediction_sha256") == prediction_sha256:
            raise RetrospectiveError(f"{other} was mirrored earlier for this prediction, or cannot be read: only the "
                                     "earliest registration counts")
    if committed_at(first["commit"]) >= round_time:
        raise RetrospectiveError("the registration was mirrored after its round was published")
    return first["commit"]


def commit_time(repo: Path) -> Callable[[str], int]:
    return lambda sha: int(subprocess.run(["git", "-C", str(repo), "show", "-s", "--format=%ct", sha], check=True,
                                          capture_output=True, text=True).stdout)


# --- the page -------------------------------------------------------------------------------------------------

def render(result: dict) -> str:
    d, pl = result["decision"], result["placebo"]
    num = lambda x, places=3: "n/a" if x is None else f"{x:.{places}f}"  # noqa: E731
    lines = [
        "# The brief-version retrospective", "",
        f"**Verdict: {d['verdict']}.** Placebo {'passed' if d['placebo_passes'] else 'did not pass'} "
        f"(p = {num(result['p'], 4)}, nominal {result['nominal_rate']}); calibration "
        f"{'passed' if d['calibration_passes'] else 'did not pass'} (p = {num(result['calibration']['p'], 4)}); "
        "minimum effect "
        f"{'met' if d['minimum_effect_met'] else 'not met'}. Field credit assignment: {d['field_credit_assignment']}.",
        "",
        f"{result['changes']} brief versions landed on {len(result['change_days'])} days between "
        f"{result['window']['first_day']} and {result['window']['last_day']}; {result['universe']} rows. "
        f"Real T = {num(result['T'])}. Over {pl['draws']} sets of fake change days, T ran {num(pl['T_min'])} to "
        f"{num(pl['T_max'])}, median {num(pl['T_median'])}, and {pl['at_least_real']} were at least the real one.", "",
        "| signal | evaluated | flagged | rate | between-segment sd | placebo median sd | excess | p (exploratory) |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for name, s in result["signals"].items():
        lines.append(f"| {name} | {s['evaluated']} | {s['flagged']} | {num(s['rate'])} | {num(s['between_sd'])} | "
                     f"{num(s['placebo_between_sd_median'])} | {num(s['excess_sd'])} | {num(s['exploratory_p'])} |")
    lines += ["", f"- Minimum effect: an excess of at least {result['minimum_effect']} in one signal.",
              f"- {pl['own_test_reject_share']:.3f} of the fake sets would be called an effect by a chi-square test "
              "alone. That is why the decision ranks against fake dates instead.",
              "- The rank alone passes more often than its nominal rate when nothing happened, because the fake sets "
              "share their days with one another and never with the real set. The calibration re-reads the same "
              f"comparison on {result['calibration']['shifts']} time-shifted copies of the outcomes, and can only "
              "withhold an effect.",
              "- Per-signal p values are exploratory and decide nothing.",
              "- An effect says the outcomes move with the brief's land dates, in either direction. It does not say "
              "the brief got better.",
              f"- Registration {result['seal']['registration']}, prediction sha256 "
              f"{result['prediction_sha256']}, script commit {result['script_commit']}.", ""]
    return "\n".join(lines)


# --- the command line -----------------------------------------------------------------------------------------

def load_inputs(prediction: dict, snapshot: Path, owed: Path) -> tuple[list[tuple[int, Row]], recall.Ledger]:
    chains = [r for r in recall.read_jsonl(snapshot / "interventions.jsonl.gz") if isinstance(r, dict)]
    cut = sum(bool(c.get("history_truncated")) for c in chains)
    if cut:
        raise RetrospectiveError(f"{cut} chains have a truncated history: their opening rows are unknown")
    openings = [row for row in map(opening_row, chains) if row is not None]
    owed_rows, _ = recall.read_owed(owed)
    return universe(openings, Window(prediction)), recall.Ledger(openings, owed_rows)


def dump(doc: dict) -> bytes:
    return (json.dumps(doc, sort_keys=True, ensure_ascii=True, indent=1) + "\n").encode("ascii")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m retrospective.brief", description=(__doc__ or "").split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("check", "run"):
        p = sub.add_parser(name)
        p.add_argument("--snapshot", type=Path, required=True)
        p.add_argument("--owed", type=Path, required=True)
    sub.choices["run"].add_argument("--registration", type=Path, required=True, help="the by-id read of the finding")
    sub.choices["run"].add_argument("--round", type=Path, required=True, help="the drand round, as a mirror serves it")
    sub.choices["run"].add_argument("--dev-notes", type=Path, required=True,
                                    help="a qontinui-dev-notes checkout whose origin/main was just fetched")
    sub.choices["run"].add_argument("--script-commit", required=True)
    sub.choices["run"].add_argument("--out", type=Path, required=True)
    sub.add_parser("register").add_argument("--out", type=Path, required=True)
    sub.add_parser("confirm").add_argument("--registration", type=Path, required=True,
                                           help="the by-id read of the finding, before it is mirrored")
    args = parser.parse_args(argv)
    try:
        return COMMANDS[args.command](args)
    except (RetrospectiveError, recall.RecallError, registrations.RegistrationError, SealError, OSError, ValueError, KeyError,
            subprocess.CalledProcessError) as exc:
        print(f"REFUSED: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


def cmd_check(args: argparse.Namespace) -> int:
    prediction, digest = load_prediction()
    problems = check_pins(prediction, args.snapshot, args.owed)
    if problems:
        raise RetrospectiveError("pins do not match: " + "; ".join(problems))
    rows, ledger = load_inputs(prediction, args.snapshot, args.owed)
    counts = {name: len(p) for name, p in points(rows, ledger).items()}
    print(f"prediction {digest}: every pin matches; {len(rows)} rows, evaluated {counts}")
    return 0


def cmd_register(args: argparse.Namespace) -> int:
    _, digest = load_prediction()
    params = load_seal_params()
    number = drand.named_round(int(time.time()), params)
    title, body = registrations.build_retrospective(prediction_sha256=digest, round_number=number,
                                                    fallback_pulse_time=drand.round_time(number, params))
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "title.txt").write_bytes(title.encode("utf-8"))
    (args.out / "body.md").write_bytes(body.encode("utf-8"))
    print(f"round {number} at {registrations.utc(drand.round_time(number, params))}; body sha256 "
          f"{registrations.body_sha256(body)}; post within {drand.MIN_NAMED_ROUND_MARGIN // 60} minutes")
    return 0


def cmd_confirm(args: argparse.Namespace) -> int:
    finding = finding_row(json.loads(args.registration.read_bytes()))
    reg = sound_registration(finding, load_prediction()[1], load_seal_params())
    print(f"{finding['finding_id']} is a sound registration of this prediction for round {reg['round']}: mirror it")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    prediction, digest = load_prediction()
    problems = check_pins(prediction, args.snapshot, args.owed)
    if problems:
        raise RetrospectiveError("pins do not match: " + "; ".join(problems))
    finding = finding_row(json.loads(args.registration.read_bytes()))
    seed, sealed = verified_seed(finding, json.loads(args.round.read_bytes()), digest, load_seal_params())
    sealed["mirror_commit"] = check_mirror(finding, registrations.DevNotesMirror(args.dev_notes), digest,
                                           commit_time(args.dev_notes),
                                           drand.round_time(sealed["round"], load_seal_params()))
    rows, ledger = load_inputs(prediction, args.snapshot, args.owed)
    result = {"schema": SCHEMA, "prediction_sha256": digest, "script_commit": args.script_commit, "seal": sealed,
              "pins": prediction["pins"], **analyse(prediction, load_thresholds(), rows, ledger, seed)}
    args.out.mkdir(parents=True, exist_ok=True)
    outputs = {"result.json": dump(result), "result.md": render(result).encode("utf-8")}
    for name, data in outputs.items():
        (args.out / name).write_bytes(data)
        print(f"{name} sha256={sha256_bytes(data)}")
    print(f"verdict: {result['decision']['verdict']} p={result['p']}")
    return 0


COMMANDS = {"check": cmd_check, "register": cmd_register, "confirm": cmd_confirm, "run": cmd_run}


if __name__ == "__main__":
    raise SystemExit(main())
