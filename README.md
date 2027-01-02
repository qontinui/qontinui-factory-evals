# qontinui-factory-evals

The evaluator for one question: does the qontinui software factory get better
at improving itself? Its definitions, thresholds and seed protocol are fixed
here, in public, before any measurement is made.

The programme is plan
`2026-12-07-nothing-measures-whether-the-factory-improves-its-own-ability-to-improve`,
designed in the report `reports/2026-12-07-rsi-programme.md`. Both live in
qontinui-dev-notes, which is private, and so do the results ledgers. The
registrations are findings in coord, which is private too. So a public reader
can check the files here, their hashes and the seal parameters, but not the
registrations or the results.

## What is here

| File | What it fixes |
|---|---|
| `DEFINITIONS.md` | The level being measured (the ratified `success_metric/autonomous-task-horizon` v1, verbatim), the population, sizes, cohorts, the success conditions, the replay, and the evidence verdicts. |
| `THRESHOLDS.toml` | Every number those definitions decide with: coverage floors, label recall, the noise-arm nominal rate, planted-regression power and size, sample sizes, the placebo, and the tripwires. |
| `SEAL.md` | How replay seeds are sealed by time: the schedule, freeze, run and closing registrations, and the pinned drand and NIST client parameters. |
| `seal/vectors/` | A recorded drand round, a NIST beacon pulse and its signing certificate, for the tests. |
| `tests/` | Checks that the three files are consistent and that the ratified body is embedded byte for byte. For the seal: verifies the recorded NIST pulse in full (certificate id, RSA signature, output value), and recomputes the drand chain hash, the round arithmetic and both example seeds. The drand round's BLS signature is checked by the seal client (`seal/drand.py`, tests in `tests/test_seal_client.py`), not here. |
| `ci/poetry-requirements.txt` | The versions and file hashes CI installs Poetry with. |
| `design/power_sim.py` | The simulation behind the replay's design numbers in `THRESHOLDS.toml`. It reads no factory data, and it needs numpy, which the tests do not install. `--tasks N` runs it at another size, with the planted truths kept as shares of the tasks (plan Phase 10). |
| `horizon/census.py` | Runs before the table: units in and out by reason, cohort by size-bucket counts, coverage, and which conditions each cohort can apply. Exits 1 when there is nothing to compute. |
| `horizon/compute.py` | The level: success per size bucket per monthly cohort (DEFINITIONS.md sections 3 to 7), H50 and H80, the comparison reading, the strata, the guards and the E2 validation, from a snapshot chain under qontinui-dev-notes `ledgers/horizon/snapshots/`. Standard library only, no clock and no network, so a re-run at the same commit on the same snapshot and `pins.json` reproduces `table.json` byte for byte. |
| `pins/ratified.py` | The pin check: the drift since the ratified versions and one of the four pin states of DEFINITIONS.md section 2, written to `pins.json`, the only way the pin state enters a table. |
| `weekly/snapshot.py` | The weekly snapshot procedure (plan Phases 1, 3b and 4): takes a snapshot of coord's and the plan library's records into qontinui-dev-notes `ledgers/horizon/snapshots/<date>/`, chains it into `STATUS.md`, and verifies a published one. Before a row is hashed, each e-mail address that qontinui-dev-notes' own personal data scan refuses is replaced (`redact` does the same to a snapshot published earlier, and `scan` checks files about to be published). A snapshot's manifest names this repository, the commit and this path, and `verify` reads the procedure there. Its offline suites are `tests/snapshot_fixes.py` and `tests/snapshot_ledger.py`, run by `tests/test_snapshot_suites.py`. |
| `weekly/run.py` | The weekly horizon run (plan Phase 3b, run by Phase 4): owner tenant, snapshot, pin check, table and labels (the stranded-owed check, the recall table and the operator-touch series; none that fails is fatal), stops if a file to publish holds an e-mail address qontinui-dev-notes' personal data scan refuses, then prints the publish plan to `<scratch>/run.json`. It reads and computes; it publishes nothing and registers no gate. Its recipe is in its docstring. Offline suite: `tests/test_run.py`. |
| `labels/recall.py` | The recall table (plan Phase 7): recall and a precision floor, each with a Wilson 95% interval, of every automated later-state signal against the errors operator tips record and against the frozen operator-caught list, from one snapshot. A signal counts only after it detects every one of its planted failures. Standard library only, no clock and no network. Tips are a reference, never an outcome. Suite: `tests/test_recall.py`. |
| `labels/owed.py` | The stranded-owed check (plan Phase 7): re-reads from coord (`coord_pr_status`, `coord_gate_inspect`) every owed item the overlord left at least 72 hours earlier and reads it landed, watched, not watched or UNKNOWN; written to qontinui-dev-notes `ledgers/horizon/owed/<date>.jsonl`. A failed read is never "not watched". Suite: `tests/test_owed.py`. |
| `replay/census.py` | The replay eligibility census (plan Phase 10): from a pinned weekly snapshot's land records, the landed single-repository plan phases in qontinui-claude-config and qontinui-schemas over 60 days whose landed range added tests that fail at its first parent and pass at its tip. `collect` reads GitHub and runs the tests in scratch checkouts; `count` is pure and writes `census.json` and `census.md`. It runs no replay. Offline suite: `tests/test_replay_census.py`. |
| `labels/touch.py` | The operator-touch series (plan Phase 8): a week of operator actions from the served operator-input summary (`coord_query_operator_input_summary`, kept verbatim as `operator-inputs.json`), its human/unknown split and coverage, per shipped unit; review-feed undo heads, `agent_write_tier` changes and GitHub events under the operator's login as cross-checks, never summed; the 7 operator-caught errors as its tenant-wide validation (fewer than 4 seen, with too few unread rows to reach 4: a floor), with coord's answer about each error's own session beside it and never counted in it; the pending operator questions beside it. Never a denominator. Written to qontinui-dev-notes `ledgers/horizon/touch/<date>.json`. Suite: `tests/test_touch.py`. |
| `retrospective/brief.py` | The S1 brief-version retrospective with its placebo (plan Phase 9): whether the later-state outcomes of `/next-move` rows (re-grade class flips, repeated nudges, stranded owed work) move with the days its brief changed more than with fake days drawn from the sealed seed (`THRESHOLDS.toml` `[placebo]`). `run` refuses unless the registration, its drand round and every pin hold. Suite: `tests/test_retrospective.py`. |
| `retrospective/brief-version.prediction.json` | The registered prediction: every parameter of that analysis, its decision rule, its power and the sha256 of its inputs and code. Changing it, or `brief.py`, after registration makes it another analysis. It pins `seal/registrations.py` as of 54762695, which has changed since, so `brief.py run` refuses on `main`: reproduce the published run at 54762695. |
| `retrospective/design.py` | The design simulation behind it: how often the decision fires on made-up outcomes. It uses the days of the evaluated rows, never a real flag. |
| `horizon/publish.py` | Posts a month's page to the plan library as `investigation_report` `factory-horizon-<YYYY-MM>` and reads it back by digest. The page is the table, its notes, the recall table, a line of owed verdict counts, the week's operator-touch section and the brief-version retrospective's verdict with what it decides for a successor plan. |
| `seal/params.py` | Reads the pinned parameters from `SEAL.md`'s `seal-parameters` block and `THRESHOLDS.toml`, and from nowhere else. |
| `seal/errors.py` | `SealError`, the one exception of the seal client, with a stable machine-readable reason. |
| `seal/drand.py` | The drand client (`SEAL.md` section 3): the chain check, round arithmetic, the BLS signature check with `py_ecc`, and fetching a round under the pinned chain hash from the pinned mirrors. Suite: `tests/test_seal_client.py`. |
| `seal/nist.py` | The NIST beacon fallback (`SEAL.md` section 4): the pulse serialization, its RSA and output-value checks, a new certificate's conditions, and pulse selection. Suite: `tests/test_seal_client.py`. |
| `seal/seed.py` | The seed (`SEAL.md` section 5), a role's instant, and the labelled seed streams every seeded choice draws from. Suite: `tests/test_seal_client.py`. |
| `seal/schedule.py` | The schedule arithmetic: the lattice, role weeks, instants, freeze windows, pool cutoffs and the settle window. Suite: `tests/test_seal_client.py`. |
| `seal/registrations.py` | The six registration bodies of `SEAL.md` section 6, the void reasons each can decide (section 7), the `STATUS.md` mirror line as first committed, and the coord findings door with `stood_at` and `names_closure`. Suite: `tests/test_registrations.py`. |
| `seal/settle.py` | What the `settle` workflow runs (`.github/workflows/settle.yml`, dispatched only): the settling read of a drand round from every mirror, and the freeze read of qontinui-claude-config's activity record with its bridged gaps. Suite: `tests/test_settle.py`. |
| `replay/task.py` | A replay task, the landing pull request's withheld tests, and the truncated clone that cannot see past the base. Suite: `tests/test_replay_task.py`. |
| `replay/score.py` | Scores one replicate outside the agent's container: the task-wrong exit, a rejected test patch, the withheld tests laid over the patched tree, and the local and docker executors. Suite: `tests/test_replay_task.py`. |
| `replay/controls.py` | The controls every run carries: impossible tasks, seeded defects and the noise arm. Suite: `tests/test_replay_task.py`. |
| `replay/regress.py` | The planted-regression arm: which tasks the run seed sabotages, and the degraded patches. Suite: `tests/test_replay_task.py`. |
| `replay/eligibility.py` | The run's own eligibility check, `replay.eligibility_check_runs` times per candidate in the pinned image. Suite: `tests/test_replay_task.py`. |
| `replay/egress.py` | The agent container's only way out: a CONNECT proxy that allows the model endpoint alone and logs every refusal. Suite: `tests/test_replay_task.py`. |
| `replay/image/`, `replay/image.lock` | The one container image the check, the scorer and the agent run in, and the digest the evaluator commit pins; code that needs it refuses while the digest is empty. Built by `.github/workflows/image.yml`. |
| `replay/compare.py` | The paired sign-flip permutation test, its interval, rises, falls and flat (`DEFINITIONS.md` section 8), and the reader of a run's `scores.json`. Suite: `tests/test_replay_analysis.py`. |
| `replay/calibrate.py` | The calibration's pass rule, the design power and the verdict table, from a run's `scores.json`, written to `calibration.json`. Suite: `tests/test_replay_analysis.py`. |
| `replay/verdict.py` | Evidence conditions 1 to 4 and the order of decision (`DEFINITIONS.md` section 9), from the runs ledger, written to `verdict.json`. Suite: `tests/test_replay_analysis.py`. |
| `replay/run.py` | The replay's only entry point: refuses unless the run was carried out (its beacon published and verified, every registration it names standing at the round), derives the seed and the plan of work, materialises the arms, runs and scores every replicate within the cost cap, and writes `scores.json`, the runs ledger, a manifest and the closing registration. A run found void still executes and records why. Suite: `tests/test_replay_run.py`. |

Results are written to qontinui-dev-notes under `ledgers/horizon/`, never to
this repository.

## What the replay can and cannot show

At its registered size, 30 tasks with 3 replicates per arm, the replay can see
a regression that halves success: its design power is 0.864 to 0.877 at a mean
success of 0.5, and 0.542 at 0.3, below the 0.8 a calibration needs. So it can
show rises, a plateau and an overfit. It will rarely tell `compounding` from
`improvement-loop`, because those turn on whether the second gain is at least
the first, and the interval of that difference is about as wide as a gain the
replay is built to see.

The design simulation's verdict table gives each verdict's rate under four
planted truths: nothing improves, or a first gain on 15 of the 30 tasks
followed by a second gain that stopped, is half as large, or is as large:

- when nothing improves, it reached `plateau` at 0.915 to 0.920, and
  `compounding` and `improvement-loop` in no draw;
- an equal second gain reached `compounding` at 0.00005 to 0.00040, and
  `unknown` with reason `second_gain_unresolved` at 0.861 to 0.992;
- a second gain half the first reached `improvement-loop` at 0.004 to 0.028.
  Its commonest reading was `unknown` with reason `outside_verdict_set` at a
  mean success of 0.5 (0.711 and 0.712), and `second_gain_unresolved` at 0.3
  (0.583);
- an equal second gain also reached `improvement-loop`, falsely, at 0.001 to
  0.006. At a mean success of 0.5 that is about as often as the half-size
  gain reached it truly (0.004 to 0.005), so an `improvement-loop` verdict
  there is no evidence that the second gain fell short;
- a second gain that stopped read `outside_verdict_set` at 0.936 to 0.987,
  and `plateau` at 0.002 to 0.057, although the first gain was real.

So the expected verdict for a loop that keeps improving is `unknown`: with
reason `second_gain_unresolved` when the second gain is as large as the
first, and for one half as large, most often `outside_verdict_set` at a mean
success of 0.5. The calibration publishes the same table on its own tasks
before the verdict run (`DEFINITIONS.md` section 8), and the design numbers
are in `THRESHOLDS.toml` `[replay]`.

## Registrations

`DEFINITIONS.md`, `THRESHOLDS.toml` and `SEAL.md` are registered: a coord
finding with topic `factory-horizon` names the commit and the sha256 of each
file. A change to any of them is a new registration. It restarts the
programme (`SEAL.md` section 2, step 5): every arm is frozen again, and every
run and comparison is read again. So a change needs a reason that does not
depend on results already seen.

This repository holds no credential and no records from the factory's
private stores. What it carries of the factory's own content is the ratified
metric text in `DEFINITIONS.md` section 1, with the names, versions and hashes
of the documents it was ratified with, and a few aggregate counts cited from
the report: the 4,335 units of its baseline walk (`DEFINITIONS.md` section 3),
and the 162 verdicts and 7 operator-caught errors that two validation checks
are sized from (`THRESHOLDS.toml` `[validation]`). Nothing in it is secret:
the seal protects seeds by time, not by secrecy.

## Running the tests

    poetry install
    poetry run python -m pytest -q

Python 3.12 and Poetry 2.4 or later; the dependencies are pinned in
`poetry.lock`, and `poetry.toml` keeps a relock off any release less than 14
days old. CI runs the same tests on every pull request and on `main`.

## Changing this repository

Changes land by pull request once the `main` ruleset exists. It is created
right after the first commit, and the repository's rulesets show what GitHub
enforces. Review by a session that did not author a change is a convention,
not a rule: every agent pushes as one GitHub identity, so no rule can tell the
author from the reviewer. `.qontinui/config.yml` makes coord's merge train
escalate, rather than land on its own, any pull request that touches the
registered files, the seal vectors, the tests that guard them, the design
simulation, CI and its dependency pins, or that policy file. An escalation
holds the pull request for review; it is not a lock, because an agent session
can clear it.
