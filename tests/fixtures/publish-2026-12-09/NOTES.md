# Reading notes — horizon table 2026-12-09

These notes sit beside `table.md`, `table.json` and `pins.json`. They are not computed by `horizon/compute.py`.

- **The May and June 2026 cohorts read 0% success, and that is an artefact.** coord has recorded `first_shipped_at` only since late August 2026, so a unit that shipped before then has no ship time, and condition (a) cannot be met for it. Do not read the 2026-05 and 2026-06 rows as measured failure. July and August are partly affected.
- **Only the 2026-10 cohort clears the verification coverage floor** (coverage 0.655). Every other cohort is labelled "presence only", and condition (d) is not applied to it.
- **Condition (c) is applied nowhere.** The snapshot's `reverts` source is UNKNOWN. Red-main episodes appear only as a guard, with ambiguous attribution.
- **Pins:** `ratified in session, not recorded in coord`, with drift 3 (`initiative/current-initiative` is served at v25 against the ratified v22). Ratification question 5610f541 is still `pending`.
- **Reproduce:** at qontinui-factory-evals `17d4e5cc8fc67a0253f9e6179e0f484b1a3679dd`, under Python 3.12, run `python -m horizon.compute <qontinui-dev-notes>/ledgers/horizon/snapshots 2026-12-09 --out <dir> --script-commit 17d4e5cc8fc67a0253f9e6179e0f484b1a3679dd --pins pins.json`. The output's `table.json` has sha256 `138017fb7bf460aee668d8d7276db61db967677bb8899300f10b59d9e02e3c24`, byte for byte, as two independent runs on 2026-12-10 showed.
