"""retrospective/: the brief-version retrospective on synthetic ledgers and the recorded drand round.

Every row here is made up; no snapshot row from the factory is committed."""

from __future__ import annotations

import copy
import gzip
import hashlib
import json
import math
import os
import subprocess
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest

from labels import recall
from retrospective import brief, design
from seal import drand, registrations
from seal.params import load_seal_params, load_thresholds

ROOT = Path(__file__).resolve().parent.parent
PARAMS = load_seal_params()
ROUND = json.loads((ROOT / "seal/vectors/drand-default-round-6708597.json").read_text())
SEED = "ab" * 32
FINDING_ID = "00000000-0000-4000-8000-000000000001"


@pytest.fixture
def prediction() -> dict:
    return brief.load_prediction()[0]


def row(i: int, at: str, *, session: str | None = None, stop_class: str = "A", verb: str = "leave",
        key: str | None = None, regrades: str | None = None, mode: str = "live", version: str = "next-move/pr1 2026-10-10") -> dict:
    cid = f"c4a1{i:04x}-1111-4111-8111-{i:012x}"
    return {"id": cid, "intervention_id": cid, "claude_code_session_id": session or f"session-{i}", "observed_at": at,
            "stop_class": stop_class, "verb": verb, "mode": mode, "brief_version": version, "history": [],
            "evidence": {"blocker_key": key, "regrade_of": {"blocker_key": regrades} if regrades else None}}


def read(signal: str, chains: list[dict], owed: dict | None = None) -> bool | None:
    return brief.SIGNALS[signal](chains[0], recall.Ledger(chains, owed))


# --- the prediction ---

def test_the_prediction_pins_this_script_and_the_thirty_landed_versions(prediction):
    for name in ("retrospective/brief.py", "retrospective/design.py"):
        assert prediction["pins"]["files"][name] == hashlib.sha256((ROOT / name).read_bytes()).hexdigest(), \
            f"{name} changed after the prediction was written: the registration no longer names this analysis"
    assert len(prediction["changes"]) == 30
    assert len({c["version"] for c in prediction["changes"]}) == 30
    assert len(brief.Window(prediction).changes) == 25
    assert prediction["design"]["nominal_rate"] == load_thresholds()["placebo"]["nominal_rate"]


def test_the_window_leaves_every_row_its_whole_later_week(prediction):
    window = brief.Window(prediction)
    assert window.date(0) == "2026-10-09" and window.date(window.days - 1) == "2026-12-14"
    assert not set(window.candidates) & set(window.changes)
    assert set(window.candidates) | set(window.changes) == set(range(1, window.days))


def test_a_pin_that_does_not_match_is_named(prediction, tmp_path):
    # The registered code pins hold at the run's own commit (54762695), not on every later main, so the test pins its own.
    prediction["pins"]["files"] = {"SEAL.md": brief.sha256_bytes((ROOT / "SEAL.md").read_bytes()), "README.md": "0" * 64}
    problems = brief.check_pins(prediction, tmp_path, tmp_path / "owed.jsonl")
    assert "README.md" in problems[0] and "missing" not in problems[0]
    assert len(problems) == 4 and all("missing" in p for p in problems[1:])


# --- the signals: planted failures, and what is not evaluated ---

@pytest.mark.parametrize(("first", "later", "link"), [
    ("A", "E", {"regrades": "k"}), ("B", "A", {"key": "k"}), ("A", "B", {"key": "other", "regrades": "k"})])
def test_a_rereading_of_the_blocker_in_another_class_is_a_flip(first, later, link):
    chains = [row(1, "2026-11-02T10:00:00Z", session="s", stop_class=first, key="k"),
              row(2, "2026-11-09T10:00:00Z", session="s", stop_class=later, **link)]
    assert read("regrade-class-flip", chains) is True


@pytest.mark.parametrize(("change", "expected"), [
    ({"stop_class": "A"}, False), ({"key": "other"}, None), ({"stop_class": "U"}, None), ({"session": "other"}, None),
    ({"at": "2026-11-09T10:00:01Z"}, None), ({"at": "2026-11-02T09:00:00Z"}, None)])
def test_a_rereading_that_agrees_is_false_and_one_not_read_is_none(change, expected):
    later = {"at": "2026-11-03T10:00:00Z", "session": "s", "stop_class": "B", "key": "k", **change}
    chains = [row(1, "2026-11-02T10:00:00Z", session="s", key="k"), row(2, later.pop("at"), **later)]
    assert read("regrade-class-flip", chains) is expected


@pytest.mark.parametrize("first", [{"stop_class": "U", "key": "k"}, {"key": None}, {"key": "obligation-k"}])
def test_a_row_with_no_class_or_no_blocker_of_its_own_is_not_evaluated(first):
    chains = [row(1, "2026-11-02T10:00:00Z", session="s", **first),
              row(2, "2026-11-03T10:00:00Z", session="s", stop_class="B", key=first["key"], regrades=first["key"])]
    assert read("regrade-class-flip", chains) is None


def test_null_evidence_and_a_null_session_are_not_evaluated():
    chains = [{**row(1, "2026-11-02T10:00:00Z", verb="nudge"), "evidence": None, "claude_code_session_id": None}]
    assert [read(name, chains) for name in brief.SIGNALS] == [None, None, None]


def test_a_chain_is_read_at_its_opening_live_next_move_row():
    first = row(1, "2026-11-02T10:00:00Z", stop_class="A")
    shadow = {**row(2, "2026-11-01T10:00:00Z", mode="shadow"), "intervention_id": first["id"]}
    audit = {**row(3, "2026-11-20T10:00:00Z", stop_class="E", version="overlord-audit/v1"),
             "intervention_id": first["id"], "history": [shadow, first]}
    got = brief.opening_row(audit)
    assert (got["id"], got["stop_class"], got["history"]) == (first["id"], "A", [])
    later = {**row(6, "2026-11-03T10:00:00Z", stop_class="B"), "intervention_id": first["id"], "history": [first]}
    assert brief.opening_row(later)["stop_class"] == "A"
    assert brief.opening_row(row(4, "2026-11-02T10:00:00Z", version="overlord-audit/v1")) is None
    assert brief.opening_row(row(5, "2026-11-02T10:00:00Z", mode="shadow")) is None


@pytest.mark.parametrize(("verbs", "expected"), [
    (("nudge", "nudge"), True), (("nudge", "leave"), False), (("leave", "nudge"), None)])
def test_repeat_nudge_counts_among_nudges_only(verbs, expected):
    chains = [row(1, "2026-11-02T10:00:00Z", session="s", verb=verbs[0]),
              row(2, "2026-11-04T10:00:00Z", session="s", verb=verbs[1])]
    assert read("repeat-nudge", chains) is expected


@pytest.mark.parametrize(("entry", "expected"), [
    ({"in_scope": True, "row_verdict": "stranded"}, True), ({"in_scope": True, "row_verdict": "clear"}, False),
    ({"in_scope": True, "row_verdict": "unknown"}, None), ({"in_scope": False, "row_verdict": "stranded"}, None),
    (None, None)])
def test_an_unknown_owed_row_is_never_not_stranded(entry, expected):
    chains = [row(1, "2026-11-02T10:00:00Z")]
    assert read("stranded-owed", chains, {chains[0]["id"]: entry} if entry else {}) is expected


def test_a_correction_at_the_same_time_is_not_the_opening_row():
    first = {**row(9, "2026-11-02T10:00:00Z", stop_class="A"), "recorded_at": "2026-11-02T10:00:05Z"}
    fixed = {**row(1, "2026-11-02T10:00:00Z", stop_class="B"), "recorded_at": "2026-11-02T11:00:00Z",
             "intervention_id": first["id"], "history": [first]}
    assert fixed["id"] < first["id"] and brief.opening_row(fixed)["stop_class"] == "A"


def write_ledger(path: Path, chains: list[dict]) -> Path:
    (path / "interventions.jsonl.gz").write_bytes(gzip.compress("\n".join(map(json.dumps, chains)).encode()))
    (path / "owed.jsonl").write_text("")
    return path / "owed.jsonl"


def test_the_later_state_is_read_from_opening_rows_too(prediction, tmp_path):
    first = row(1, "2026-11-02T10:00:00Z", session="s", verb="nudge")
    answer_row = row(2, "2026-11-03T10:00:00Z", session="s", verb="leave")
    corrected = {**row(3, "2026-11-04T10:00:00Z", session="s", verb="nudge"), "intervention_id": answer_row["id"],
                 "history": [answer_row]}
    rows, ledger = brief.load_inputs(prediction, tmp_path, write_ledger(tmp_path, [first, corrected]))
    assert [r["verb"] for _, r in rows] == ["nudge", "leave"]
    assert brief.repeat_nudge(rows[0][1], ledger) is False


def test_a_truncated_history_is_refused(prediction, tmp_path):
    owed = write_ledger(tmp_path, [{**row(1, "2026-11-02T10:00:00Z"), "history_truncated": True}])
    with pytest.raises(brief.RetrospectiveError, match="truncated history"):
        brief.load_inputs(prediction, tmp_path, owed)


def test_the_universe_is_the_window_in_time_order(prediction):
    rows = [row(1, "2026-10-09T09:00:00Z"), row(2, "2026-12-14T23:59:59Z"), row(3, "2026-10-08T23:59:59Z"),
            row(4, "2026-12-15T00:00:00Z"), row(5, "2026-10-10T01:00:00+02:00"), row(9, "2026-10-09T08:00:00Z")]
    got = brief.universe(rows, brief.Window(prediction))
    # Row 9 is first of its day though its id sorts last; row 5's UTC day is the 9th.
    assert [(day, r["id"][4:8]) for day, r in got] == [(0, "0009"), (0, "0001"), (0, "0005"), (66, "0002")]


# --- the statistic ---

def test_q_is_the_pearson_statistic_of_the_segments():
    series = brief.Series([(0, True), (0, True), (0, False), (0, False), (1, True), (1, False), (1, False),
                           (1, False)], 3)
    q, filled = series.read([1, 2])
    r = Fraction(3, 8)
    assert q == (4 * (Fraction(1, 2) - r) ** 2 + 4 * (Fraction(1, 4) - r) ** 2) / (r * (1 - r))
    assert filled == 2  # the last day holds no row
    assert series.between_sd(q) == pytest.approx(0.125)


def test_a_signal_that_cannot_vary_adds_nothing():
    flat = brief.Series([(0, False), (1, False)], 2)
    got = brief.reading({"flat": flat}, [1])
    assert not flat.evaluable and got["T"] == 0 and got["df"] == 0


@pytest.mark.parametrize(("x", "df", "expected"), [
    (3.841458820694124, 1, 0.05), (5.991464547107979, 2, 0.05), (7.814727903251179, 3, 0.05),
    (9.487729036781154, 4, 0.05), (37.65248413348277, 25, 0.05), (0, 4, 1.0), (5, 0, 1.0)])
def test_chi2_sf_at_known_quantiles(x, df, expected):
    assert brief.chi2_sf(x, df) == pytest.approx(expected, abs=1e-9)


def test_a_tied_draw_counts_against_the_real_one():
    assert brief.rank_p(5, [5, 4, 6]) == (2, 0.75)


@pytest.mark.parametrize(("p", "calibrated", "excess", "verdict", "field"), [
    (0.05, 0.05, 0.05, "effect", "allowed"), (0.051, 0.01, 0.5, "placebo-failed", "not built"),
    (0.01, 0.051, 0.5, "calibration-failed", "not built"), (0.01, 0.01, 0.049, "below-minimum-effect", "not built")])
def test_the_decision(p, calibrated, excess, verdict, field):
    got = brief.decide(p, calibrated, 0.05, {"a": -1.0, "b": excess}, 0.05)
    assert (got["verdict"], got["field_credit_assignment"]) == (verdict, field)


def test_nothing_evaluable_is_unknown_never_a_pass():
    got = brief.decide(None, None, 0.05, {}, 0.05)
    assert got["verdict"] == "unknown" and got["placebo_passes"] is None
    assert got["field_credit_assignment"].startswith("not built")


class Offsets:
    """A stand-in stream that hands out the rotations a test names."""

    def __init__(self, *offsets: int):
        self.offsets = list(offsets)

    def randbelow(self, n: int) -> int:
        return self.offsets.pop(0)


def test_the_calibration_rotates_in_row_order_and_counts_ties():
    pts = {"a": [(0, True), (0, True), (1, False), (1, False), (2, False), (2, False)]}
    # Cut before day 1: real T = 6, fake (cut before day 2) = 1.5. One set cannot have a spread, so use two fakes.
    cuts = [[1], [2], [2, 1]]
    real, hits, p = brief.calibrate(pts, cuts, 3, 3, Offsets(0, 2, 3))

    def g(flags):
        series = {"a": brief.Series(list(zip([0, 0, 1, 1, 2, 2], flags)), 3)}
        t = [float(brief.reading(series, c)["T"]) for c in cuts]
        return brief.gap(t[0], t[1:])

    t, f = True, False
    rotations = [g([t, t, f, f, f, f]), g([f, f, t, t, f, f]), g([f, f, f, t, t, f])]
    assert real == pytest.approx(rotations[0])
    assert hits == sum(x >= rotations[0] - brief.TIE for x in rotations) >= 1  # the zero offset ties the real one
    assert hits < 3 and p == (1 + hits) / 4


# --- the whole analysis ---

def ledger_with(prediction: dict, planted: bool) -> tuple[list[tuple[int, dict]], recall.Ledger]:
    """Six nudges a day; when planted, they repeat in every other real segment and nowhere else."""
    window, chains, i = brief.Window(prediction), [], 0
    for day in range(window.days):
        segment = sum(c <= day for c in window.changes)
        for j in range(6):
            i += 2
            repeats = segment % 2 == 1 if planted else j == day % 6
            at = f"{window.date(day)}T{10 + j}:00:00Z"
            chains.append(row(i, at, session=f"s{i}", verb="nudge"))
            chains.append(row(i + 1, at.replace(":00:00Z", ":30:00Z"), session=f"s{i}", version="next-move/x",
                              verb="nudge" if repeats else "leave"))
    chains = [c for c in map(brief.opening_row, chains) if c]
    return brief.universe(chains[::2], window), recall.Ledger(chains, {})  # odd rows are later state only


def small(prediction: dict, shifts: int = 39) -> dict:
    out = copy.deepcopy(prediction)
    out["calibration"]["shifts"] = shifts
    return out


def test_a_planted_effect_at_the_real_days_is_found(prediction):
    prediction = small(prediction)
    got = brief.analyse(prediction, load_thresholds(), *ledger_with(prediction, True), SEED)
    assert got["decision"]["verdict"] == "effect"
    assert got["p"] == 1 / 201 and got["placebo"]["draws"] == len(got["placebo"]["T"]) == 200
    assert sum(s["n"] for s in got["signals"]["repeat-nudge"]["segments"]) == got["universe"] == 6 * 67
    assert got["signals"]["stranded-owed"]["evaluable"] is False


def test_outcomes_blind_to_the_days_show_no_effect(prediction):
    prediction = small(prediction)
    got = brief.analyse(prediction, load_thresholds(), *ledger_with(prediction, False), SEED)
    assert got["decision"]["verdict"] != "effect"


def test_the_seed_alone_decides_the_draws(prediction):
    prediction = small(prediction, 9)
    inputs = ledger_with(prediction, True)
    first, again, other = (brief.analyse(prediction, load_thresholds(), *inputs, s) for s in (SEED, SEED, "cd" * 32))
    assert brief.dump(first) == brief.dump(again)
    assert first["placebo"]["days_sha256"] != other["placebo"]["days_sha256"]
    assert first["T"] == other["T"]


def test_the_simulation_computes_the_instruments_statistic(prediction):
    window = brief.Window(prediction)
    rng = np.random.default_rng(7)
    pts = sorted((int(d), bool(f)) for d, f in zip(rng.integers(0, window.days, 90), rng.random(90) < 0.3))
    cut_sets = [window.changes, sorted(window.candidates[:25])]
    counts = np.bincount([d for d, _ in pts], minlength=window.days).astype(float)
    flags = np.array([f for _, f in pts], dtype=float)
    by_day = design.shifted(flags, np.array([d for d, _ in pts]), np.array([4]), window.days)
    got = design.q_values(by_day, counts, design.masks(cut_sets, window.days))
    rolled = [(d, f) for (d, _), f in zip(pts, [f for _, f in pts][-4:] + [f for _, f in pts][:-4])]
    for i, p in enumerate((pts, rolled)):
        for j, cuts in enumerate(cut_sets):
            assert got[i, j] == pytest.approx(float(brief.Series(p, window.days).read(cuts)[0]))


# --- the registration and the round ---

def finding(prediction_sha: str = "0" * 64, *, number: int = ROUND["round"], late: int = 0) -> dict:
    when = drand.round_time(number, PARAMS)
    _, body = registrations.build_retrospective(prediction_sha256=prediction_sha, round_number=number,
                                                fallback_pulse_time=when)
    return {"finding_id": FINDING_ID, "body": body, "created_at": registrations.utc(when - 86400 + late)}


def test_a_verified_round_gives_the_seed():
    seed, sealed = brief.verified_seed(finding(), ROUND, "0" * 64, PARAMS)
    raw = bytes.fromhex(ROUND["signature"]) + bytes.fromhex(FINDING_ID.replace("-", ""))
    assert seed == hashlib.sha256(raw).hexdigest() == sealed["seed"]


@pytest.mark.parametrize(("doc", "round_json", "sha", "why"), [
    (finding(), ROUND, "1" * 64, "another prediction"),
    (finding(late=60), ROUND, "0" * 64, "earlier than the earliest round"),
    (finding(), {**ROUND, "signature": "00" * 96}, "0" * 64, "does not verify"),
    (finding(number=ROUND["round"] + 1), ROUND, "0" * 64, "does not verify"),
    ({**finding(), "body": "not a registration"}, ROUND, "0" * 64, "not a registration"),
    (finding(), [ROUND], "0" * 64, "not a JSON object")])
def test_an_unsound_registration_or_round_is_refused(doc, round_json, sha, why):
    with pytest.raises(brief.RetrospectiveError, match=why):
        brief.verified_seed(doc, round_json, sha, PARAMS)


def answer(row: dict | None = None, **change) -> dict:
    return {"findings": [row or finding()], "finding_id_applied": FINDING_ID, "superseded_by": None, **change}


@pytest.mark.parametrize(("doc", "why"), [
    (answer(findings=[], superseded_by="x"), "superseded"), (answer(findings=[]), "exactly one"),
    (finding(), "whole by-id answer"), ([], "whole by-id answer"),
    (answer(finding_id_applied="other"), "not the one asked for"),
    (answer({**finding(), "body": None}), "carries no")])
def test_only_coords_whole_answer_for_a_live_finding_is_read(doc, why):
    assert brief.finding_row(answer())["finding_id"] == FINDING_ID
    with pytest.raises(brief.RetrospectiveError, match=why):
        brief.finding_row(doc)


OTHER = "00000000-0000-4000-8000-000000000002"


def dev_notes(path: Path, mirrored: list[tuple[str, str]], when: int) -> Path:
    """A repository whose history mirrors each (id, body), one commit each, dated `when`."""
    def git(*args: str) -> None:
        subprocess.run(["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                       check=True, capture_output=True, env={**os.environ, "GIT_COMMITTER_DATE": f"{when} +0000"})
    path.mkdir()
    git("init", "-q", "-b", "main")
    for fid, body in mirrored:
        for name, text in registrations.mirror_files("retrospective", fid, body.split("\n", 1)[0], body).items():
            target = path / name
            target.parent.mkdir(parents=True, exist_ok=True)
            old = target.read_text() if target.exists() else ""
            target.write_text(old + text + "\n" if name == registrations.STATUS_PATH else text)
        git("add", "-A")
        git("commit", "-q", "-m", "mirror")
    if not mirrored:
        git("commit", "-q", "--allow-empty", "-m", "nothing")
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    return path


@pytest.mark.parametrize(("mirrored", "late", "why"), [
    ([(FINDING_ID, "0")], 0, None), ([(OTHER, "1"), (FINDING_ID, "0")], 0, None),
    ([(FINDING_ID, "0"), (OTHER, "0")], 0, None), ([], 0, "never mirrored"),
    ([(OTHER, "0"), (FINDING_ID, "0")], 0, "only the earliest"), ([(FINDING_ID, "1")], 0, "not the one its mirror"),
    ([(FINDING_ID, "0")], 1, "after its round")])
def test_only_the_earliest_mirrored_registration_counts(tmp_path, mirrored, late, why):
    at = drand.round_time(ROUND["round"], PARAMS)
    repo = dev_notes(tmp_path / "n", [(fid, finding(d * 64)["body"]) for fid, d in mirrored], at - 1 + late)

    def check() -> str:
        return brief.check_mirror(finding(), registrations.DevNotesMirror(repo), "0" * 64, brief.commit_time(repo), at)

    if why is None:
        assert len(check()) == 40
    else:
        with pytest.raises(brief.RetrospectiveError, match=why):
            check()


# --- the command line ---

def test_register_names_a_round_a_day_ahead(tmp_path, capsys):
    assert brief.main(["register", "--out", str(tmp_path)]) == 0
    reg = registrations.parse((tmp_path / "body.md").read_text())
    assert reg["kind"] == "retrospective" and reg["prediction_sha256"] == brief.load_prediction()[1]
    assert (tmp_path / "title.txt").read_text() == registrations.title_for("retrospective")


@pytest.mark.parametrize(("late", "code"), [(0, 0), (60, 2)])
def test_confirm_stops_a_void_registration_before_it_is_mirrored(tmp_path, capsys, monkeypatch, late, code):
    monkeypatch.setattr(brief, "load_prediction", lambda: ({}, "0" * 64))
    (tmp_path / "f.json").write_text(json.dumps(answer(finding(late=late))))
    assert brief.main(["confirm", "--registration", str(tmp_path / "f.json")]) == code
    assert ("mirror it" in capsys.readouterr().out) is (code == 0)


def test_run_refuses_before_it_reads_an_outcome(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(brief, "load_inputs", lambda *a: pytest.fail("the rows were read"))
    args = ["run", "--snapshot", str(tmp_path), "--owed", str(tmp_path / "o"), "--registration", str(tmp_path / "f"),
            "--round", str(tmp_path / "r"), "--dev-notes", str(tmp_path), "--script-commit", "0" * 40, "--out", str(tmp_path / "out")]
    assert brief.main(args) == 2
    assert "pins do not match" in capsys.readouterr().err and not (tmp_path / "out").exists()


def test_run_writes_both_outputs_from_a_sound_registration(tmp_path, capsys, monkeypatch, prediction):
    prediction, digest = small(prediction, 9), "0" * 64
    window, chains, i = brief.Window(prediction), [], 0
    for day in range(window.days):
        i += 2
        chains += [row(i, f"{window.date(day)}T10:00:00Z", session=f"s{i}", verb="nudge"),
                   row(i + 1, f"{window.date(day)}T11:00:00Z", session=f"s{i}", verb="nudge" if day % 3 else "leave")]
    (tmp_path / "manifest.json").write_text("{}")
    (tmp_path / "interventions.jsonl.gz").write_bytes(gzip.compress("\n".join(map(json.dumps, chains)).encode()))
    (tmp_path / "owed.jsonl").write_text("")
    prediction["pins"] = {"files": {}, "owed_sha256": brief.sha256_bytes(b""), "snapshot": {
        "manifest_sha256": brief.sha256_bytes(b"{}"),
        "interventions_gz_sha256": brief.sha256_bytes((tmp_path / "interventions.jsonl.gz").read_bytes())}}
    monkeypatch.setattr(brief, "load_prediction", lambda: (prediction, digest))
    (tmp_path / "f.json").write_text(json.dumps(answer()))
    (tmp_path / "r.json").write_text(json.dumps(ROUND))
    notes = dev_notes(tmp_path / "n", [(FINDING_ID, finding()["body"])], drand.round_time(ROUND["round"], PARAMS) - 9)
    out = tmp_path / "out"
    assert brief.main(["run", "--snapshot", str(tmp_path), "--owed", str(tmp_path / "owed.jsonl"), "--registration",
                       str(tmp_path / "f.json"), "--round", str(tmp_path / "r.json"), "--dev-notes", str(notes), "--script-commit", "0" * 40,
                       "--out", str(out)]) == 0
    result = json.loads((out / "result.json").read_bytes())
    assert result["seal"]["registration"] == FINDING_ID and result["placebo"]["draws"] == 200
    assert result["decision"]["verdict"] in (out / "result.md").read_text()
    assert math.isfinite(result["calibration"]["G"])
