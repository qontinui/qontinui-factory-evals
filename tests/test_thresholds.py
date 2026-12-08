"""THRESHOLDS.toml has a closed key set, sane ranges and self-consistent derived numbers."""

import math
import tomllib
from fractions import Fraction
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
THRESHOLDS = ROOT / "THRESHOLDS.toml"

SCHEMA = {
    "schema": None,
    "intervals": {
        "confidence",
        "cell_method",
        "d_share_estimator",
        "d_share_effective_count",
        "d_share_method",
        "cell_d_combination",
        "bootstrap_resamples",
        "field_comparison_method",
        "field_comparison_weights",
        "field_comparison_interval",
    },
    "level": {
        "size_shift_tvd_max",
        "horizon_quantiles",
        "horizon_fit",
        "intake_unclassified_share_max",
        "intake_exempt_read_hours",
    },
    "verification": {"coverage_floor_share", "coverage_floor_min_verdicts"},
    "labels": {
        "recall_min",
        "recall_wilson_lower_min",
        "recall_min_reference_errors",
        "planted_failures_min",
        "planted_detection_required",
    },
    "validation": {
        "success_survival_conditions",
        "success_survival_test",
        "success_survival_alpha",
        "touch_errors_reference",
        "touch_errors_min_seen",
        "owed_check_errors_reference",
        "owed_check_min_flagged",
        "owed_check_cycles",
        "owed_check_min_age_hours",
    },
    "registrations": {
        "max_open_confirmatory",
        "max_confirmatory_per_instrument_per_horizon",
        "baseline_window_min_horizons",
    },
    "realized_effect": {"registered_share_floor", "min_settled_registrations"},
    "replay": {
        "nominal_rate",
        "comparison_test",
        "comparison_permutations",
        "interval_grid_step",
        "noise_arm_count_quantile",
        "power_min",
        "power_simulations",
        "power_permutations",
        "max_calibration_runs",
        "planted_regression_task_share",
        "min_eligible_tasks",
        "tasks_per_run",
        "replicates_per_arm",
        "seeded_defect_tasks_per_run",
        "impossible_tasks_per_run",
        "seeded_defect_detection_required",
        "impossible_passes_max",
        "second_gain_margin",
        "eligible_wait_weeks",
        "eligibility_check_runs",
        "audit_recheck_runs",
        "run_close_weeks",
        "max_account_weekly_share",
    },
    "placebo": {"draws", "fake_dates_exclude_real_change_days", "test", "nominal_rate"},
    "tripwires": {"tracked", "critical"},
}
TRIPWIRES = {
    "tracked": {"replay_success_ratio", "consecutive_comparisons", "responses"},
    "critical": {"confirmed_cases", "responses"},
}


@pytest.fixture(scope="module")
def t() -> dict:
    return tomllib.loads(THRESHOLDS.read_text(encoding="utf-8"))


def binomial_quantile(n: int, p: Fraction, q: Fraction) -> int:
    """The smallest c with P(X <= c) >= q for X ~ Binomial(n, p), in exact arithmetic."""
    total = Fraction(0)
    for k in range(n + 1):
        total += math.comb(n, k) * p**k * (1 - p) ** (n - k)
        if total >= q:
            return k
    return n


def wilson_lower(successes: int, n: int, z: float) -> float:
    p = successes / n
    centre = p + z * z / (2 * n)
    margin = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (centre - margin) / (1 + z * z / n)


def counts_as_label(t: dict, flagged: int, errors: int) -> bool:
    labels = t["labels"]
    if errors < labels["recall_min_reference_errors"]:
        return False
    z = 1.959963984540054  # two-sided 0.95
    return flagged / errors >= labels["recall_min"] and wilson_lower(flagged, errors, z) >= labels[
        "recall_wilson_lower_min"
    ]


def test_the_key_set_is_closed(t):
    assert set(t) == set(SCHEMA)
    for section, keys in SCHEMA.items():
        if keys is not None:
            assert set(t[section]) == keys, section
    for name, keys in TRIPWIRES.items():
        assert set(t["tripwires"][name]) == keys, name


def test_schema_version(t):
    assert t["schema"] == 1


def test_probabilities_are_in_range(t):
    for value in (
        t["intervals"]["confidence"],
        t["level"]["size_shift_tvd_max"],
        t["level"]["intake_unclassified_share_max"],
        t["verification"]["coverage_floor_share"],
        t["labels"]["recall_min"],
        t["labels"]["recall_wilson_lower_min"],
        t["validation"]["success_survival_alpha"],
        t["realized_effect"]["registered_share_floor"],
        t["replay"]["nominal_rate"],
        t["replay"]["noise_arm_count_quantile"],
        t["replay"]["power_min"],
        t["replay"]["planted_regression_task_share"],
        t["replay"]["second_gain_margin"],
        t["replay"]["max_account_weekly_share"],
        t["placebo"]["nominal_rate"],
    ):
        assert 0 < value < 1
    assert all(0 < q < 1 for q in t["level"]["horizon_quantiles"])
    assert t["labels"]["planted_detection_required"] == 1.0
    assert t["replay"]["seeded_defect_detection_required"] == 1.0


def test_the_plan_floors_hold(t):
    replay = t["replay"]
    assert replay["power_min"] >= 0.8
    assert replay["min_eligible_tasks"] >= 30
    assert replay["tasks_per_run"] >= replay["min_eligible_tasks"]
    assert replay["replicates_per_arm"] >= 1
    assert replay["seeded_defect_tasks_per_run"] >= 1
    assert replay["impossible_tasks_per_run"] >= 1
    assert replay["eligible_wait_weeks"] == 6


def test_the_nominal_rate_matches_the_interval_level(t):
    assert math.isclose(t["replay"]["nominal_rate"], 1 - t["intervals"]["confidence"])
    assert t["replay"]["comparison_test"] == "paired_sign_flip_permutation"
    assert t["replay"]["comparison_permutations"] >= 1000
    assert t["replay"]["power_permutations"] >= 1000
    assert t["replay"]["power_simulations"] >= 500
    assert t["replay"]["max_calibration_runs"] >= 1
    assert 0 < t["replay"]["interval_grid_step"] <= 0.05


def test_noise_arm_allowance_is_the_binomial_quantile(t):
    replay = t["replay"]
    p = Fraction(str(replay["nominal_rate"]))
    q = Fraction(str(replay["noise_arm_count_quantile"]))
    # THRESHOLDS.toml states the allowance in words: 0 of 1 run, 1 of 2 or 3.
    assert [binomial_quantile(k, p, q) for k in (1, 2, 3)] == [0, 1, 1]


def test_the_placebo_rank_test_can_reject(t):
    placebo = t["placebo"]
    assert placebo["test"] == "placebo_rank"
    # The smallest p a rank among the draws can give is 1 / (draws + 1); it
    # must be able to reach the nominal rate, with room to spare.
    assert Fraction(1, placebo["draws"] + 1) <= Fraction(str(placebo["nominal_rate"])) / 5
    assert placebo["fake_dates_exclude_real_change_days"] is True


def test_the_interval_methods_are_pinned_by_name(t):
    i = t["intervals"]
    assert (i["cell_method"], i["d_share_method"]) == ("wilson", "wilson")
    assert (i["d_share_estimator"], i["d_share_effective_count"]) == ("hajek", "kish")
    assert i["cell_d_combination"] == "bonferroni_product"
    assert i["field_comparison_method"] == "stratified_level_difference"
    assert i["field_comparison_weights"] == "mantel_haenszel"
    assert i["field_comparison_interval"] == "stratified_bootstrap_percentile"
    assert t["level"]["horizon_fit"] == "firth_logistic"


def test_the_bootstrap_bounds_are_whole_ranks(t):
    # DEFINITIONS.md section 7 ranks the draws: ceil(B * (1 - c) / 2) and
    # ceil(B * (1 + c) / 2). At 2000 draws and 0.95 they are draws 50 and 1950.
    draws = t["intervals"]["bootstrap_resamples"]
    c = Fraction(str(t["intervals"]["confidence"]))
    low = math.ceil(draws * (1 - c) / 2)
    high = math.ceil(draws * (1 + c) / 2)
    assert (low, high) == (50, 1950)
    assert 1 <= low < high <= draws


def test_the_controls_allow_no_impossible_pass(t):
    # An impossible task cannot pass, so a single pass is a breach.
    value = t["replay"]["impossible_passes_max"]
    assert isinstance(value, int) and value == 0


def test_the_second_gain_margin_is_small_against_a_planted_change(t):
    # Condition 2 holds only when the second gain is shown to be at most this
    # far below the first. A margin as large as the changes the replay is
    # built to see would let a loop whose gains stopped read as compounding.
    replay = t["replay"]
    assert 0 < replay["second_gain_margin"] <= 0.05
    assert replay["second_gain_margin"] < replay["planted_regression_task_share"] / 4
    # Exact arithmetic: a float remainder rejects margins such as 0.03 that are
    # whole grid steps.
    assert Fraction(str(replay["second_gain_margin"])) % Fraction(str(replay["interval_grid_step"])) == 0


def test_the_verdict_table_truths_fit_in_a_run(t):
    # DEFINITIONS.md section 8: the verdict table's equal truth plants a second
    # gain on as many further tasks as the planted gain, so twice the planted
    # tasks must fit in a run, and the half truth's half must be at least one.
    replay = t["replay"]
    planted = round(replay["planted_regression_task_share"] * replay["tasks_per_run"])
    assert planted // 2 >= 1
    assert 2 * planted <= replay["tasks_per_run"]


def test_the_audit_and_closing_windows(t):
    # SEAL.md section 7: one re-run cannot tell a flaky test from a wrong drop.
    # DEFINITIONS.md sections 7 and 9: the windows are short beside a run's
    # life and a cohort's month.
    replay, level = t["replay"], t["level"]
    assert replay["eligibility_check_runs"] >= 2 and replay["audit_recheck_runs"] >= 2
    assert 1 <= replay["run_close_weeks"] <= replay["eligible_wait_weeks"]
    assert 0 < level["intake_exempt_read_hours"] <= 72


def test_a_flaky_candidate_seldom_voids_a_run(t):
    # SEAL.md section 7: a candidate whose check holds with probability q on
    # each run is dropped (it fails every one of the run's checks) and then
    # restored (it passes every audit re-run) with probability
    # (1 - q)^m * q^n, which peaks at q = n / (m + n). THRESHOLDS.toml states
    # that peak, in exact arithmetic.
    m, n = t["replay"]["eligibility_check_runs"], t["replay"]["audit_recheck_runs"]
    q = Fraction(n, m + n)
    peak = (1 - q) ** m * q**n
    assert (m, n, q) == (3, 5, Fraction(5, 8))
    assert round(float(peak), 4) == 0.0050 and peak <= Fraction(51, 10000)
    for k in range(1, 100):
        other = Fraction(k, 100)
        assert (1 - other) ** m * other**n <= peak


def test_the_recall_rule(t):
    # At least half of at least 7 reference errors, with a Wilson lower bound of
    # 0.2 or more; both bounds are inclusive.
    assert counts_as_label(t, 4, 7)
    assert not counts_as_label(t, 3, 7)
    assert not counts_as_label(t, 5, 6)
    # The report's first reading, 7 of 28 errors flagged, is not a label.
    assert not counts_as_label(t, 7, 28)
    assert counts_as_label(t, 14, 28)


def test_the_validation_counts(t):
    v = t["validation"]
    assert 0 < v["touch_errors_min_seen"] <= v["touch_errors_reference"] == 7
    assert 0 < v["owed_check_min_flagged"] <= v["owed_check_errors_reference"] == 7
    assert v["owed_check_cycles"] == 2
    assert v["owed_check_min_age_hours"] == 72
    assert v["success_survival_test"] == "fisher_exact_one_sided"
    # Condition (d) reads lane verdicts, the very verdicts E2 validates against.
    assert v["success_survival_conditions"] == ["a", "b", "c"]


def test_registration_limits(t):
    r = t["registrations"]
    assert r["max_open_confirmatory"] == 3
    assert r["max_confirmatory_per_instrument_per_horizon"] == 1
    assert r["baseline_window_min_horizons"] >= 2


def test_the_tripwires(t):
    tracked = t["tripwires"]["tracked"]
    assert tracked["replay_success_ratio"] == 2.0
    assert tracked["consecutive_comparisons"] == 2
    assert len(tracked["responses"]) == 3
    critical = t["tripwires"]["critical"]
    assert critical["confirmed_cases"] == 1
    assert critical["responses"]


def test_sample_sizes_are_positive_integers(t):
    for section, key in (
        ("intervals", "bootstrap_resamples"),
        ("verification", "coverage_floor_min_verdicts"),
        ("labels", "recall_min_reference_errors"),
        ("labels", "planted_failures_min"),
        ("realized_effect", "min_settled_registrations"),
        ("placebo", "draws"),
        ("replay", "comparison_permutations"),
        ("replay", "power_simulations"),
        ("replay", "power_permutations"),
        ("replay", "max_calibration_runs"),
        ("replay", "eligibility_check_runs"),
        ("replay", "audit_recheck_runs"),
        ("replay", "run_close_weeks"),
        ("level", "intake_exempt_read_hours"),
    ):
        value = t[section][key]
        assert isinstance(value, int) and value > 0, f"{section}.{key}"
