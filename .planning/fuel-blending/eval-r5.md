# Evaluator r5: sensor-confirmed tank % (build r3, feat/fuel-blending c44ec1b5)

Evaluator r5, 2026-12-20. Fresh clone `~/.hermes/cache/scratch/mg-eval5`, no commits to feat.
Judged against contract.md Review r5 (C05, C06, C07, C09 F12, C10, C13 r5) and the C23
rebase rule. Tests: `eval-r5-tests/`.

## Verdict

Feature code: APPROVE (no BLOCKER, no contract violation found). The independent r5
references agree with the code on every swept case and every API hand case, on SQLite and
PostgreSQL 16.

Integration: MAJOR (F13). The branch cannot be rebased onto today's upstream/main by the
daily cron (textual conflict), and the obvious manual resolution silently ships a
duplicate migration number 172 that the whole existing test suite accepts. Renumber to 174
at the rebase and add a duplicate-number guard; details below.

## Runs (CT236, /root/mg-eval5, compose -p mgeval5)

Runner `eval-r5-tests/ev5run.sh`; fuel set = `eval-r5-tests/fuelset.txt` (ci.yml PG order:
tests/migrations first, then integration, then unit). Trees = `git archive` of each ref
plus the eval-r5 files. Feat tree on the existing `mygarage-test:local` image (no dep change
in the fork range); the two rebased trees on a throwaway `mgeval5-test:rebased` image built
from the rebased `Dockerfile.test` (upstream e0a91b6b adds pyotp), removed afterwards.

| Tree | Run | Result |
|---|---|---|
| feat c44ec1b5 | eval-r5 files only, SQLite | `1740 passed, 1 skipped` (skip = PG leg of the migration test) |
| feat c44ec1b5 | fuel set + eval-r5, SQLite | `4735 passed, 11 skipped` (skips = PG params of migration tests) |
| feat c44ec1b5 | fuel set + eval-r5 + dialect probe, PG 16 | `4747 passed` (0 skipped), `EV5-DIALECT=postgresql`, `EV5-MIG pg 172_add_fuel_blending` |
| rebase-dup172 (conflicts resolved, number kept) | tests/migrations/ + fuel set + test_auth + test_auth_sessions_api + test_pg_ci_path, SQLite | `1 failed, 5766 passed, 774 skipped`; the 1 = eval-r5 `test_ev5_migration_numbers_are_unique` (`{'172': 2}`) |
| rebase-dup172 | same (minus pg_ci_path) + probe, PG 16 | `1 failed, 6508 passed, 29 skipped`; same single failure |
| rebase-fixed (renumbered 174) | same as dup, SQLite | `5767 passed, 770 skipped` |
| rebase-fixed | same as dup, PG 16 | `6509 passed, 29 skipped` |

A first SQLite run failed 3 parity/create_all tests with `No module named 'app.models.'`:
macOS AppleDouble `._*` files from my tarball. Removed (4685 files), rerun green as above;
not a code issue. CT236 memory 4096 for the runs, restored: `pct config 236` ->
`memory: 2048` (no lock). Stack down -v, image removed, `/root/mg-eval5` removed; live
container `mygarage` untouched (`Up 7 hours (healthy)` before and after).

## 1. Semantics vs Review r5

| Item | Result | Evidence |
|---|---|---|
| C10 chain, effective + computed | PASS | `test_ev5_chain_matches_reference`: 1000 random sequences (1-14 fills, shuffled ids, same-day ties, times, missing odometers) x {capacity, no capacity}; exact Fraction reference written from the C09/C10 text (own half-up), equality on every value except exact 0.005 ties. Coverage counter: 653 remaining==0 full fills (L == cap or > cap), 271 gauge-0 partials, 119 "1 mL short after a NULL" fills (asserted computed NULL), 256 confirmed on partial-without-gauge, 218 confirmed on missed fills, 229 confirmed 0, 240 confirmed 100, 812 computed values seeded only by a previous confirmed value, 1727 NULL-after-NULL |
| Edit / clear / delete of a confirmed fill | PASS | `test_ev5_chain_after_editing_or_deleting_a_confirmed_fill`: 700 sequences, each with the confirmed value changed, cleared, and the fill deleted; every value equals the reference. API: f2 confirmed 30 -> f3 20; edit to 50 -> 30; clear -> f2 47.50 computed, f3 28.75; set 100 -> 55; delete f2 -> f3 10; unrelated edit keeps a stored 0 |
| remaining == 0 restart only | PASS | hand: 50 L into 50 and 50.5 into 50 after a NULL -> 30; 49.999 -> NULL; gauge 0 -> restart, gauge 0.01 -> NULL |
| No capacity | PASS | every computed NULL, confirmed values still effective (pure + API `test_sensor_without_capacity_is_the_default`) |
| C06 current-% precedence | PASS | API walk: tank_history (f1 10) -> sensor (f2 40, fuel_record_id) -> typed wins (`request`) -> newest partial w/o gauge, no sensor -> 422 `current_pct` (an older sensor value is not used, as C06 says "newest liquid fill") -> missed fill with sensor 55 -> `sensor` -> next partial 28 -> clear sensor -> 422 -> full E0 restart -> `tank_history` 0 |
| C07 F10/F11 | PASS | `test_ev5_calculator_matches_reference`: 2000 random cases (327 tiny tanks < 3 L, 208 full/over-full, 205 equal pumps, 500 targets placed within 0.01 pp of an endpoint, 240 reachable all-A/all-B endpoints); fill/A/B/result equal the reference exactly and `reachable == abs(result_pct - target) <= 0.01` in every case and branch. Same-result-same-flag check across equal pumps / distinct all-A / full tank (47.50 %). 3000 tiny-tank cases: no reachable plan misses by > 0.01 |
| C09 F12 classifier | PASS | 26,620-row table (11 vehicle types x 11 secondary x 11 fuel_type_used x missed x 5 amount shapes x confirmed) vs a reference from the C09 r5 text. API: PHEV missed unset -> skipped (47.50 carried), PHEV missed `gasoline` -> NULL, PHEV missed `electric` -> skipped, PHEV missed with sensor 30 -> counts (57.50), LPG bi-fuel unset / `propane_lpg` -> skipped, petrol missed unset -> NULL. Probe: a missed propane-bottle refill (tank_size_kg + qty) on a petrol vehicle is skipped (47.50) |
| C10 validation | PASS | create and PUT 422 for 100.01, -0.01, 12.345, 101, "abc"; 0, 100, 0.01, 99.99, 45.5 accepted with no parent change; 422 on kWh and propane create, on PUT adding a sensor to a kWh row, on PUT adding kWh to a row with a sensor (merged check); clearing it in the same PUT passes; read-share PUT 403 |

## 2. Audit of the generator's flipped tests

Every flip listed in log.md was checked against the diff (`git diff c399bf82 c44ec1b5`)
and Review r5's wording ("after a NULL the chain stays NULL until a confirmed value or a
remaining == 0 fill"; first fill with fuel left -> NULL; C07 rounded-result rule).

| Test | Change | Ruling |
|---|---|---|
| test_fuel_blend `test_missed_fillup_is_null_..._stays_null` | 3: 50 -> None, 4: 30 -> None | justified (30 L unknown left both times) |
| `test_no_entered_pct_..._next_stays_null`, `test_partial_without_gauge_..._next_stays_null` | 70/30 -> None | justified |
| `test_first_fill_with_fuel_already_in_is_null` | 50 -> None | justified ("including the first liquid fill") |
| `test_partial_with_a_gauge_after_a_null_stays_null` | 85 -> None | justified (15 L unknown) |
| test_fuel_components delete-fill-1 step, `..._next_stays_null` | 50/70 -> None | justified |
| frozen single-fuel dict | +2 null keys | justified (C04 list) |
| eval-r4 out-of-order step | f4 70 -> None, f3 28 -> None | justified |
| eval-r4 capacity-restore check | `f3 == 28` -> `f1 == 20` | justified but narrowed (F15) |
| eval-r4 null-triggers | f3 10 -> None, f5 50 -> None | justified |
| ev4 sweep `ref_plan` | reachable on rounded result (full, equal, distinct) | justified (C07 r5) |
| ev4 F10/F11 probes | assert fixed behaviour | justified; F11 probe is now true by definition |
| ev4 `ref_chain` | strict by default + confirmed | justified, but the generator edited the evaluator's reference (self-grading risk); my independent r5 reference agrees on 1000 + 2100 sequences, so no impact |
| ev4 restart-count test | adds `shown == 0` | strengthened |

Registry/header edits (test_136 list, column classification 39 -> 40 + header, export
schema/JSON coverage, CSV v6 header lists, v10 corpus header/row, test_172 `_NEW_COLUMNS`)
are C04 (ii)/(iii) edits for the new column. No other assertion was removed or loosened.

## 3. Export/import and migration

- JSON v11 round trip (`TestRoundTrip::test_json_round_trip`): sensor values 0, 100 (on a
  missed fill), none, 33.33, none; exported, imported into a fresh vehicle: confirmed and
  effective tank % equal per date (0, 100, 91, 33.33, NULL). PASS both DBs.
- CSV v10 round trip: `Tank Ethanol Confirmed (%)` = `0.00,100.00,,33.33,`; imports back
  with the same values per date, including the missed fill. PASS both DBs.
- Import bounds: 100.01, -1, nan -> row refused; 12.345 -> stored 12.35; 1e1 -> 10.00
  (CSV and JSON). See F14.
- Migration: `test_ev5_sensor_column_type_and_rerun_keeps_values` (both legs):
  FATAL, nullable, no default, PG NUMERIC(5,2), a stored 37.25 survives two reruns, one
  column. Generator's test_172 (incl. rerun on the earlier 172 shape) ran on both legs,
  0 skipped on PG.
- No version bump: accepted. JSON 11 / CSV 10 exist only on this unreleased branch
  (upstream/main is still JSON 10 / CSV 9 at e0a91b6b), so no released file has the
  v11/v10 shape without the column. The only files in the wild are CT236 test exports from
  build r2; they import (missing column reads as blank).

## 4. Upstream rebase hazard (C23), throwaway local rebase, not pushed

upstream/main = e0a91b6b (2026-12-20 16:17 -0600) adds `172_auth_sessions`,
`173_two_factor`; feat is still on 8b8bddf8. Cron job f4e89c9dfcb7 (`0 6 * * *`) was
created 2026-12-20 14:51, has never run (`last_run_at` null) and is currently paused
(`enabled: false`, paused 21:25); if resumed, its first run is 2026-12-21 06:00.

What the cron will do (reproduced with its exact sequence: `checkout -B`, `rebase -q
upstream/main`): **the rebase fails** at the first fork commit ee09e247 with a content
conflict in `backend/app/migrations/INDEX.md` (both sides append rows after 171). The cron
aborts, does not push, and prints "MyGarage: feat/fuel-blending conflicts with upstream, did
not push. Files: backend/app/migrations/INDEX.md". It repeats that daily until someone
rebases by hand. A second conflict, `backend/tests/unit/schemas/test_response_contract.py`
(COMPUTED_VOCAB: upstream's LoginAuthenticated/LoginChallenge vs the fork's
BlendPlanInputUsed), is hidden behind the first and appears at c399bf82; 2aca54cc
conflicts on INDEX.md again. So no silent push today.

What a by-hand resolution does: taking both INDEX.md rows (or regenerating INDEX.md) and
both COMPUTED_VOCAB entries completes the rebase with `172_add_fuel_blending.py` next to
`172_auth_sessions.py`. That tree is green on everything the repo has: tests/migrations/
(index freshness, schema parity, test_172, upstream's 172/173 test), the fuel set, the auth
suites, test_pg_ci_path: SQLite 5766 passed, PG 6508 passed. The runner orders and tracks
by stem (`172_add_fuel_blending` sorts before `172_auth_sessions`, both run), so nothing at
runtime complains either. Only the eval-r5 guard `test_ev5_migration_numbers_are_unique`
fails. The duplicate would then ride into the upstream PR (Phase 6).

Renumbered probe (`git mv` to 174 + test file to `test_174_...`, comments "migration 172"
-> 174 in 11 files, INDEX.md regenerated, no REPLACES): green on both DBs (5767 / 6509).
REPLACES is not needed and not useful: the runner ignores a REPLACES entry with no file
behind it, and without it a DB stamped `172_add_fuel_blending` (CT236 test DBs) just reruns
the idempotent 174, which also adds the sensor column to an earlier-172-shape DB.

Later-day risk: once rebased and renumbered, an upstream migration 174 collides again; it
will normally conflict in INDEX.md (same append point), but upstream changes that merge
textually and break the fork semantically (schemas, registries like COMPUTED_VOCAB,
routes) would be force-pushed by the cron with no test run.

## Findings

- F13 MAJOR (C23, integration): see section 4. Fix at the next manual rebase: resolve
  INDEX.md by regenerating and COMPUTED_VOCAB by keeping both entries, then renumber the
  fork migration to 174 (`git mv` migration + test, update comments/docstrings, regenerate
  INDEX.md, no REPLACES), log the renumber in log.md, run tests/migrations/ + the fuel set
  on both DBs before pushing. Adopt `eval-r5-tests/test_ev5_migration_numbering.py` into
  `backend/tests/migrations/` (cheap guard the repo lacks). Cron (not modified here):
  add a post-rebase gate before the force-push: at minimum a duplicate-number check plus
  `python tools/gen_migration_index.py` freshness (stdlib only, seconds); preferably push
  the rebased result to a side ref (e.g. `rebase/feat-fuel-blending`) and let CI or a
  CT236 run promote it, so a rebase that merges textually but breaks tests never replaces
  feat. Note that every cron force-push also invalidates the feat SHAs quoted in the
  planning docs.
- F14 MINOR (C10/C13): JSON and CSV import accept a sensor value finer than 2 dp and
  store it rounded half up (12.345 -> 12.35), where the API 422s. Consistent with the
  upstream importer convention (`_within_api_bounds` checks bounds, not precision, so
  converted gallons import), so not a violation of C13's wording; but the generator's test
  docstring "the import refuses what the API refuses" is true only for bounds. Planner:
  either note "imports round to 2 dp" in C10/C13 or add a precision row error.
- F15 MINOR (test audit): eval-r4 `test_edit_delete_insert_out_of_order` capacity-restore
  check now asserts only `f1 == 20` (the one value that needs no chain); asserting the full
  dict `{f4: None, f3: None, f1: 20}` after restore would keep the original intent.

## Files

eval-r5-tests/: `test_ev5_sweep.py` (-> tests/unit/services/),
`test_fuel_blending_eval_r5.py`, `test_ev5_dialect_probe.py` (-> tests/integration/routes/),
`test_ev5_migration_sensor_column.py`, `test_ev5_migration_numbering.py`
(-> tests/migrations/), `ev5run.sh`, `fuelset.txt`.
