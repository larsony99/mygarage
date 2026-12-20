# Evaluator r2: review of build r1 (feat/fuel-blending 8b8bddf8..72405898)

Evaluator: fresh clone, did not write this code. Reviewed the full diff (41 files) against
contract.md C01-C24, wrote 22 adversarial tests plus a cross-version migration script, and
ran everything on CT236 in an isolated stack (`/root/mg-eval`, compose project `mgeval`,
image `mygarage-test:local`). The live `/opt/mygarage` container was not touched (still
"Up (healthy)" after cleanup). CT236 memory was raised to 4096 for the runs and set back
to 2048 (`pct config 236` -> `memory: 2048`). One DB backend ran at a time.

Adopt-ready test code and runners: `eval-r2-tests/` (see "Adversarial tests" below).

## Verdict

**REVISE (no BLOCKER, 2 MAJOR).** The built slice is solid: the totals math, edit
semantics, permissions, migration (both databases, including the real v3.12.1 schema and
v3.12.1 code running on a migrated database) and the export/import round trip all hold
under attack, and every edit to an existing test is a legitimate literal/registration.
Two bounds holes let the API store a fill-up that its own JSON export cannot import back
(F1 on both databases, F2 on SQLite). Both are a few lines in `fuel_blend.blend_totals`
plus a schema check. Fix F1/F2, adopt the eval tests, and build r2 can proceed to the
calculator, tank tracking and frontend once Isaac answers the open decisions.

## Runs (CT236, feature branch 72405898 + eval-r2 test file)

| Run | Command (runner in eval-r2-tests/) | Result |
|---|---|---|
| Full suite, SQLite | `evrun.sh sqlite LOG <CI path list>` | `10 failed, 17132 passed, 938 skipped in 484.69s` = 7 env + 3 eval findings |
| Full suite, PG 16 | `evrun.sh pg LOG <CI path list>` | `9 failed, 18003 passed, 68 skipped in 560.73s` = 7 env + 2 eval findings |
| Eval tests, SQLite | `evrun.sh sqlite LOG tests/integration/routes/test_fuel_blending_eval_r2.py` | `3 failed, 19 passed` |
| test_172 + parity + index, PG stack | `evrun.sh pg LOG -v tests/migrations/test_172_add_fuel_blending.py tests/migrations/test_schema_parity.py tests/migrations/test_migration_index.py` | `26 passed`, 0 skipped; every test_172 case ran `[pg]` as well as `[sqlite]` |
| Real-schema migration + old code, SQLite | `evcross.sh sqlite LOG` | `migrate OK ... old tables/cols/indexes/FKs/rows unchanged`; `old-use OK ... components=0 readings=0 fills=2 capacity kept=56.78`; exit 0 |
| Same, PG | `evcross.sh pg LOG` | same three OK lines, exit 0 |
| Clean v3.12.1 (worktree at 8b8bddf8) | `evbase.sh LOG` | `7 failed, 73 passed` (the same 7) |
| Lint + tripwire | `evlint.sh LOG` | `1437 files already formatted`, `All checks passed!`, `authz-tripwire: no findings` |

The 7 environment failures, identical on clean v3.12.1 and on the branch:
`test_url_validation.py` x6 (`Hostname 'auth.example.com' resolves to private IP:
10.69.20.7`, i.e. the LAN's wildcard DNS answers for example.com/trusted.com names) and
`test_is_private_address.py::test_rejected[fe80::1]`. **Generator claim confirmed.**

Eval findings in the full runs: SQLite fails
`test_c01_component_costs_summing_past_money_max_are_422`,
`test_c01_component_litres_summing_past_the_parent_cap_are_422`,
`test_c13_whatever_create_accepts_round_trips`; PG fails the last two (PG answers the
money case 422 through the app's generic "Numeric overflow" handler:
`[ WARNING] Numeric overflow ... on POST /api/vehicles/.../fuel`).

Not re-run by the evaluator: pyright strict (generator reported 0 errors), frontend gates
(no frontend source changed except generated types), `bun run generate:api` freshness,
Playwright. There is no fork CI run on feat/fuel-blending (`gh run list --branch
feat/fuel-blending` is empty).

## Findings

### MAJOR

- **F1 (C02, C13): component litres bypass the parent's 9999.999 L cap, and the row can't
  be re-imported.** `FuelRecordCreate._components_fit_the_fill` assigns
  `self.liters = sum(...)` after field validation, so the parent `liters` bound
  (`le=9999.999`) never sees the sum; the update and import paths take
  `blend_totals(...).liters` unchecked too. Evidence (both DBs): two 6000 L components
  -> `201`, body `"liters":"12000.000"`. Exporting that vehicle and importing the JSON into
  another vehicle gives `'fuel_records': {'success': 0, 'errors': 1, ...}` because
  `_fuel_record_from_json` re-checks the parent against `FuelRecordCreate`. C13 promises
  the round trip. Fix: in `blend_totals` (one place for create, update and import) raise
  ValueError when `liters > 9999.999`; the service already maps it to 422 and the importer
  to a row error. Tests: `test_c01_component_litres_summing_past_the_parent_cap_are_422`,
  `test_c13_whatever_create_accepts_round_trips`.
- **F2 (C02, C21; SQLite): the computed parent cost is not bounded by MONEY_MAX.** Two
  components with `cost = MONEY_MAX` -> SQLite `201` with `"cost":"19999999999.98"`
  (past MONEY_MAX and past the column's NUMERIC(12,2)); PostgreSQL 422s only because the
  database overflows. Same divergence for `price_per_unit` vs UNIT_PRICE_MAX. SQLite is the
  default deployment. Fix: in `blend_totals`, 422 when `gross > MONEY_MAX` (cost <= gross
  follows) or the price passes UNIT_PRICE_MAX. Test:
  `test_c01_component_costs_summing_past_money_max_are_422`.

Contract wording added for both (C02 bounds bullet, C13 "anything the API accepts must
import back").

### MINOR

- **F3 (C05):** `test_172`'s pre-state is a hand-built 4-table schema, so "every pre-172
  table/column/index unchanged" is only proven for those 4 tables. The eval cross-version
  script closes the gap on both databases (v3.12.1 `create_all` of all 64 tables -> 172 x2
  -> all old columns, indexes, FKs and seeded rows unchanged), but it needs two code
  versions, so it can't be a normal test. Keep it as round evidence; no code change needed.
- **F4 (C05, C19):** the manual old-IMAGE boot is still not done. The eval script covers
  the code-level half: v3.12.1 ORM on the migrated DB lists fills, creates one, deletes a
  fill-up that has components and deletes the station, and the DB cascades remove the
  children (no orphans, SQLite with `PRAGMA foreign_keys=ON` as the app sets it, and PG).
- **F5 (C02, by inspection):** the parent `fuel_grade` comes from the pump labels without
  looking at `fuel_type_used`, so a diesel fill with E10-labelled components stores
  `fuel_grade = 'E10'`. The server doesn't enforce `GRADES_FOR_FUEL_TYPE` for typed grades
  either, so this is consistent with upstream; worth one line in the C18 editor (only
  offer pump labels for petrol/flex fuel types).
- **F6 (C13, informational):** the vehicle JSON import doesn't restore
  `fuel_tank_capacity_liters`. Upstream doesn't restore any vehicle column (e.g.
  `def_tank_capacity_liters`), and C13 only asks for it in the export, so this isn't a
  failure.
- **F7 (C13):** the import docs/help text about "CSV carries totals, not components" is
  not written yet (the generator already marks C13 partial for this).

### Probed and held (no finding)

- Rebate > gross 422 on create, on a rebate-only edit, and on a component replacement
  that shrinks the gross under an existing rebate. The 422 is atomic: components and totals
  are unchanged afterwards (`test_c17_replace_with_rebate_over_new_gross_is_422_and_atomic`).
- An unpriced blend keeps its typed cost through a rebate edit; a priced blend forces
  `price_basis = per_volume` and overwrites a typed price and cost; mixing cost-only and
  price-only components counts as priced (42.71 / 50 = 0.8542).
- Uniform label -> grade, mixed -> NULL, also after an edit; replacement keeps the sent
  order; blend -> kwh or propane by edit is 422; `liters: null` with components is 201.
- Single-fuel edit drift: a rebate edit on an ordinary fill keeps `fuel_grade`, litres,
  `components: []` and `blend_ethanol_pct: null`.
- Permissions (C22): a read-share user gets 403 for `components: []`, a rebate edit and a
  delete (components still in the DB), sees components in list and export, and the JSON
  import into the shared vehicle is refused. Station readings are household-global like
  the address book (`routes/address_book.py` uses only `require_auth`, no owner column):
  an unrelated user sees and deletes another user's reading, which is what C11 says.
- Export/import: CSV row shows totals, `Rebate`, `Blend Ethanol (%) = 46.00`; a same-vehicle
  re-import skips the duplicate and adds no components; an unpriced blend with a rebate and
  non-binary-exact values (33.333 L, 1.2345/L, 51.01 %, 0.001 L) round-trips exactly
  through float JSON on both databases.
- Station readings: bad `?pump_label=` 422; pct -0.01/100.01/50.005 422, 0 and 100 accepted;
  label and source are case-normalised.
- C14: `git diff 8b8bddf8..origin/feat/fuel-blending -- backend/app/services/fuel_service.py`
  has hunks only at lines 17, 105-140 and inside `FuelRecordService` (955+); none in
  `economy_sequence` (389) or `economy_periods` (451).

## Modified existing tests (C04 dispute check)

All 13 files read hunk by hunk. Every change is one of: CSV `units_version` "9" -> "10" /
JSON `export_version` "10" -> "11" literals (test_export_csv_v6_units,
test_export_schema_version, test_import_export_zero, test_import_plugin_fill_label (its
version-swap helper now strips two characters, "10," instead of "9,"),
test_import_service_visits, test_insurance_import_export); the two new fuel CSV headers in
header lists and counts (test_export_csv_v6_units, test_export_column_classification
37 -> 39 and DIMENSIONLESS_HEADERS); registrations of new columns/fields
(test_136 ADDED_AFTER_136, _money_names, test_money_input_bounds CASES gains a
FuelRecordComponentInput row, test_update_null_contract `components` unmapped);
and the C13-named tests (test_export_json_coverage gains a component spec and seeds a
component, which makes it stricter; test_export_schema_coverage maps the new column and
lists `Blend Ethanol (%)` as a derived shared header; test_import_compatibility_corpus gains
a v10 shape). No assertion was removed or loosened.

## Per contract ID

| ID | Result | Evidence |
|---|---|---|
| C01 | PASS | every listed 422 case in test_fuel_components.py passes on both legs; eval: 3-dp pct 422, components-only create 201 |
| C02 | FAIL | math and overwrite rules hold (eval C02/C17 tests pass) but F1, F2: computed totals unbounded |
| C03 | PASS | test_fuel_blend.py + response field; half-up case |
| C04 | PARTIAL | frozen single-fuel test passes, no drift found, test edits legitimate (dispute accepted); `tank_ethanol_pct` key absent until C09 |
| C05 | PARTIAL | test_172 both legs (26 passed, `[pg]` ran), cross-version script OK on both legs; manual image boot (F4) pending |
| C06-C10 | NOT BUILT | out of scope this round |
| C11 | PASS | test_station_ethanol_readings.py + eval C11 tests, both legs |
| C12 | NOT BUILT | |
| C13 | FAIL | round trip holds for normal rows (generator + eval tests) but an API-accepted row fails import (F1); docs text missing (F7) |
| C14 | PASS | test_economy_uses_the_totals passes; diff shows economy functions untouched |
| C15 | NOT BUILT | |
| C16 | PARTIAL | backend suites both legs green bar 7 env failures + eval findings; ruff, tripwire clean; pyright not re-run; frontend gates, e2e and fork CI not run |
| C17 | PARTIAL | omit/replace/[]/rebate-only/delete/vehicle delete + eval atomicity/order/kwh tests pass; tank % part waits for C09 |
| C18 | NOT BUILT | |
| C19 | NOT DONE | manual |
| C20 | PASS | each label, unknown 422, grade map; eval uniform/mixed grade after edit |
| C21 | PARTIAL | Decimal + half-up verified; F2 is a bounds gap in the same code; calculator part waits for C06 |
| C22 | PARTIAL | component write gate verified (generator + eval reader 403s, export read, import refused); blend-plan part waits for C06 |
| C23 | PASS | test_migration_index + test_schema_parity pass on the PG stack; 172 is the only 172 |
| C24 | PARTIAL | backend set/clear/bounds pass; form and manifest are frontend (dispute accepted) |

## Dispute rulings

| Dispute | Ruling | Contract change |
|---|---|---|
| C04 test-edit scope too narrow | ACCEPT: every edit is a literal, header list or registration (section above) | C04(a) names the allowed edit kinds, no loosened assertions, eval lists edited files |
| `station_ethanol_readings.created_at` without server default | ACCEPT: test_134 rejects new `func.now()` defaults (PG session zone); app writes UTC like other APP-ALWAYS columns | C11 notes it |
| C24 gallon input is frontend-only | ACCEPT: the API is litres-canonical by contract header | C24 verify moves "gal input converts" to the vehicle-form frontend test |
| `ethanol_pct` without `ethanol_source` is 422 | ACCEPT: implied by C01 "required when ethanol_pct is set" | listed explicitly in C01's 422 cases |
| JSON numbers are floats | ACCEPT with condition: existing `_json_value` convention; exact round trip shown by `test_c13_precise_component_values_survive_json_floats` (both legs) | C13 states the convention and the exact-round-trip requirement |

## Adversarial tests (eval-r2-tests/)

- `test_fuel_blending_eval_r2.py`: drop into `backend/tests/integration/routes/` (an
  existing dir, so ci.yml's PG path list needs no change). 22 tests; 19 pass, 3 fail on
  SQLite (F1 x2, F2) and 2 on PG (F1 x2). They should all pass after the F1/F2 fix.
- `eval172_crossversion.py` + `evcross.sh`: migration 172 on the real v3.12.1 schema and
  v3.12.1 ORM on the migrated DB, three phases in one test container with the v3.12.1
  backend mounted at `/base` (git worktree at 8b8bddf8) and the feature backend at `/app`.
- `evrun.sh` (suite runner: SQLite leg with `--no-deps` and `TEST_DATABASE_URL` unset, PG
  leg with the sidecar), `evbase.sh` (the 7 env failures on v3.12.1), `evtail.sh` (log
  tail without app log lines), `evlint.sh` (ruff + tripwire), `evclean.sh` (the cleanup
  below). They are CT236 helpers: compose project `mgeval`,
  `MYGARAGE_TEST_UID=0` because the clone under /root is root-owned.

## CT236 cleanup

`docker compose -p mgeval down -v` (postgres sidecar and network removed); removed
`/root/mg-eval` (incl. the base worktree), the generator's `/root/mg-test`,
`/root/mg-test2`, `mgtest-*.log`, `run-full.sh`, `run-sqlite.sh`, and every eval script
and log. No mgtest/mgtest2 containers, networks or volumes were left. Left alone:
`/root/mg-base` and `/root/mg-build.log` (Phase 0 fork build), the `mygarage-test:local`
image, the exited `kind_pare` hello-world container (not a test artifact) and the live
`mygarage` stack. CT236 memory back to `memory: 2048`.
