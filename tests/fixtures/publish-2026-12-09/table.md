# Factory horizon table — snapshot 2026-12-09

**task horizon, touch UNKNOWN.** script `17d4e5cc8fc67a0253f9e6179e0f484b1a3679dd`, manifest `b4ab9120a5f037418c845a6d5dfca92b97c739c35520db403566feeb8567f08d`, pins: ratified in session, not recorded in coord. Reading time 2026-12-09T11:34:49.373717Z.

Conditions applied in the headline: a, b, status. (c): not applied: reverts UNKNOWN: no revert_probe reader in the snapshot. Successor: UNKNOWN where the unit's status snapshot recorded no edges: that ended unit's outcome is UNKNOWN.

## Reconciliation

- units walked: 7676 (report walk 2026-12-07: 4335; difference 3341)
- without authored_at: 3225
- in population: 4451, judged: 1927
- out, no_size: 909
- out, pr_predates_authored: 5
- out, counted_under_successor: 0
- out, pending: 1509
- out, unknown: 101

Population tenant: proven (snapshot c231d9da-0ca8-4fe4-bd81-0e3d6c20339a, owner c231d9da-0ca8-4fe4-bd81-0e3d6c20339a).
Drift (published, not applied): {'size_differs_from_delivery_phases_declared': 12}.
Failures with no recorded successor: 0.

## Headline: success rate per size bucket per cohort

| cohort | label | coverage | 1 | 2 | 3 | 4-5 | 6-8 | 9+ | H50 | H80 |
|---|---|---|---|---|---|---|---|---|---|---|
| 2026-04 | presence only | UNKNOWN | – | 0.00 [0.00, 0.79] n=1 | – | 0.00 [0.00, 0.79] n=1 | – | – | no crossing (UNKNOWN (997 of 2000 bootstrap fits failed)) | no crossing (UNKNOWN (997 of 2000 bootstrap fits failed)) |
| 2026-05 | presence only | UNKNOWN | 0.00 [0.00, 0.43] n=5 | 0.00 [0.00, 0.30] n=9 | 0.00 [0.00, 0.13] n=26 | 0.00 [0.00, 0.05] n=72 | 0.00 [0.00, 0.12] n=27 | 0.00 [0.00, 0.39] n=6 | < 1 phase [< 1 phase, < 1 phase] | < 1 phase [< 1 phase, < 1 phase] |
| 2026-06 | presence only | UNKNOWN | 0.00 [0.00, 0.43] n=5 | 0.00 [0.00, 0.18] n=17 | 0.00 [0.00, 0.06] n=59 | 0.00 [0.00, 0.04] n=84 | 0.00 [0.00, 0.16] n=20 | – | < 1 phase [< 1 phase, < 1 phase] | < 1 phase [< 1 phase, < 1 phase] |
| 2026-07 | presence only | 0.000 | 0.38 [0.18, 0.61] n=16 | 0.48 [0.31, 0.66] n=27 | 0.51 [0.36, 0.66] n=41 | 0.41 [0.30, 0.52] n=71 | 0.42 [0.27, 0.59] n=33 | 0.50 [0.15, 0.85] n=4 | < 1 phase [< 1 phase, no crossing] | < 1 phase [< 1 phase, no crossing] |
| 2026-08 | presence only | 0.000 | 0.67 [0.30, 0.90] n=6 | 0.81 [0.57, 0.93] n=16 | 0.53 [0.40, 0.65] n=57 | 0.42 [0.34, 0.51] n=135 | 0.36 [0.24, 0.49] n=53 | 0.00 [0.00, 0.56] n=3 | 3.474476 [2.372644, 4.354865] | < 1 phase [< 1 phase, 1.818232] |
| 2026-09 | presence only | 0.057 | 0.59 [0.41, 0.75] n=27 | 0.52 [0.39, 0.65] n=52 | 0.50 [0.43, 0.57] n=193 | 0.38 [0.33, 0.43] n=296 | 0.29 [0.21, 0.38] n=107 | 0.43 [0.16, 0.75] n=7 | 2.430633 [1.535951, 3.023536] | < 1 phase [< 1 phase, < 1 phase] |
| 2026-10 | verified | 0.655 | 0.77 [0.52, 0.88] n=53 | 0.33 [0.18, 0.48] n=87 | 0.26 [0.12, 0.43] n=74 | 0.13 [0.06, 0.24] n=122 | 0.00 [0.00, 0.15] n=91 | 0.08 [0.00, 0.29] n=24 | 1.63463 [1.355839, 1.886519] | < 1 phase [< 1 phase, 1.074754] |

## Comparison reading (section 6.4)

Mature for comparison: 2026-04, 2026-05, 2026-06, 2026-07, 2026-08, 2026-09.
- 2026-04 vs 2026-05: size-shift TVD 0.441379, void on a, b, status
- 2026-05 vs 2026-06: size-shift TVD 0.169432, void on a, b, status
- 2026-06 vs 2026-07: size-shift TVD 0.18964, void on a, b, status
- 2026-07 vs 2026-08: size-shift TVD 0.15463, void on a, b, status
- 2026-08 vs 2026-09: size-shift TVD 0.106234, void on a, b, status

## Validation (report section 6.1 E2)

- units with a lane draw, first shipped in 2026-10-05 to 2026-11-03: 125 (reference 162)
- table: {'success_survived': 98, 'success_not': 13, 'failure_survived': 11, 'failure_not': 3}
- one-sided Fisher p: 0.256743
- flag: presence only

## Beside the headline

- H-build: UNKNOWN (the snapshot's h-build source reads UNKNOWN)
- operator touch: UNKNOWN until plan Phase 8
- revert_probe_per_100_lands: UNKNOWN (reverts UNKNOWN)
- red_main_episodes: {'pooled': True, 'window': ['2026-06-11T14:27:44.408976Z', '2026-11-25T08:50:59.310819Z'], 'episodes': 1467, 'lands': 3820, 'per_100_lands': 38.403141, 'ambiguous_attribution_share': 1.0}
- candidate_ci_minutes_per_land: UNKNOWN (no door in the snapshot)
- slot_hours_per_successful_unit: {'pooled': True, 'as_of': '2026-12-09T11:34:44.833048861Z', 'slot_hours_total': 1498.366452, 'successful_units': 622, 'per_successful_unit': 2.408949, 'note': "the file's total over every work type and its own window, not per cohort"}
- tokens_per_land: UNKNOWN (no door serves them)
- changed_lines_per_land: UNKNOWN (the snapshot carries no additions or deletions per land)

## Units whose outcome is UNKNOWN (101)

Each is listed in `table.json` `unknown_units` with the inputs that could not be read.
- successor (status snapshot 2026-12-09 recorded no edges): 101
