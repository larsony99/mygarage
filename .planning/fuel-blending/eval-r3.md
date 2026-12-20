# Evaluator r3: verification of the generator r2 fixes (feat/fuel-blending 72405898..9dd2263c)

Evaluator: fresh clone, did not write this code. Read both fix commits (26e551bc, 9dd2263c)
hunk by hunk, wrote 25 more adversarial tests (`eval-r3-tests/test_fuel_blending_eval_r3.py`)
aimed at the exact boundaries and every write path, and ran them with the generator's fuel
tests and the adopted eval-r2 file on CT236, one database at a time, in an isolated stack
(`/root/mg-eval3`, compose project `mgeval3`, existing `mygarage-test:local` image; the fix
commits change no dependency). Live `/opt/mygarage` / container `mygarage` not touched
("Up 3 hours (healthy)" before and after). CT236 memory 4096 for the runs, back to 2048
(`pct config 236` -> `memory: 2048`).

## Verdict

**APPROVE** for the decision-independent slice (build r1 + fix r2). F1 and F2 are fixed on
both databases through create, edit and JSON import, with the app's own 422 message (the PG
"Numeric overflow" handler never fires). The F5 grade rule holds for every canonical fuel
type. One new MINOR (F8: a legacy non-canonical stored `fuel_type_used` such as `Gasoline`
loses the label grade on edit) and one INFO; neither corrupts data, both carried into build
r2. The generator's noted gap (diesel vehicle, `fuel_type_used` unset) is ruled acceptable
for v1, wording added to contract.md C02/C18.

## Runs (CT236, feat 9dd2263c + eval-r3 test file + a dialect probe)

Runner `eval-r3-tests/ev3run.sh <sqlite|pg> LOG <pytest args>` (SQLite: `--no-deps`,
`TEST_DATABASE_URL` unset; PG: postgres:16 sidecar, `down -v` after).

| Run | Files | Result |
|---|---|---|
| Probe, both legs | `test_ev3_dialect_probe.py -s` | `EV3-DIALECT=sqlite` / `EV3-DIALECT=postgresql` (the PG leg really is on PG) |
| Fuel set, SQLite | probe + test_fuel_components (48) + test_import_json_fuel_components (11) + unit test_fuel_blend (43) + test_station_ethanol_readings (15) + eval_r2 (22) + eval_r3 (25) | `1 failed, 164 passed in 3.12s`; `overflow=0` |
| Fuel set, PG 16 | same | `1 failed, 164 passed in 2.78s`; `overflow=0` (`grep -c "Numeric overflow"` on the log) |
| Wider regression, SQLite | `tests/integration/routes/test_fuel*.py test_import*.py test_export*.py tests/unit/services/test_fuel*.py` | `1 failed, 1348 passed, 4 skipped in 24.91s` |
| Wider regression, PG | same | `1 failed, 1346 passed, 6 skipped in 26.37s` |

The single failure in every run is the same evaluator test,
`test_fuel_blending_eval_r3.py::test_f5_legacy_capitalised_fuel_type_in_db`
(`AssertionError: Gasoline / assert None == 'E10'`) = finding F8. Collected counts per file
from `pytest --co -q`: eval_r2 22, eval_r3 25, test_fuel_components 48,
test_import_json_fuel_components 11, test_station_ethanol_readings 15, test_fuel_blend 43.
Full suite not re-run: the fix touches only `fuel_blend.blend_totals` and its three
callers, and the wider fuel/import/export run shows no regression.

## Per finding

| Finding | Result | Evidence (both legs unless noted) |
|---|---|---|
| F1 litres cap, create | PASS | 5000.000 + 4999.999 -> 201 `liters 9999.999` and its export imports back `success_count 1`; 5000 + 5000 -> 422 `detail == LITERS_OVER_CAP`; eval-r2 `test_c01_component_litres_summing_past_the_parent_cap_are_422` passes |
| F1 rounding | PASS | component `9999.9995`, `9999.9994`, `0.0005` -> 422 `decimal_max_places` (never rounded into range); the sum of 3-dp parts is exact, so q() can't round over the cap |
| F1 edit | PASS | 9999.999 + 0.001 replacement -> 422 LITERS_OVER_CAP; liters, cost, price_per_unit, rebate, fuel_grade, components, blend_ethanol_pct identical afterwards, 2 component rows; generator `test_replacing_past_the_parent_bounds_is_422_and_atomic` passes |
| F1 JSON import | PASS | export tampered to 6000 L per component -> `success_count 0, error_count 1`, 0 fills in the target, 0 orphan component rows; eval-r2 `test_c13_whatever_create_accepts_round_trips` passes; generator's 3 new parametrised rows pass |
| F2 MONEY_MAX exact | PASS | (MONEY_MAX - 1.00) + 1.00 -> 201 `cost 9999999999.99`, stored on PG NUMERIC(12,2), round-trips via JSON |
| F2 past MONEY_MAX | PASS | MONEY_MAX + 0.01 -> 422 `detail == COST_OVER_CAP` on SQLite and PG (app's own message, not the overflow handler); 9999.999 L x UNIT_PRICE_MAX -> 422 COST_OVER_CAP; edit past it -> 422 and cost/components unchanged |
| F2 before rebate | PASS | MONEY_MAX + 0.01 with rebate 0.01 (nets to MONEY_MAX) -> 422 COST_OVER_CAP; code: `gross > MONEY_MAX` raised before the rebate is read |
| F2 price/L | PASS | 0.001 L at cost 1,000,000.00 -> 422 `detail == PRICE_OVER_CAP`; 1.000 L at 999999999.99 -> 201 `price_per_unit 999999999.9900` (stored on PG NUMERIC(13,4)) |
| rebate == gross | PASS | 23.75 rebate on a 23.75 gross -> 201 `cost 0.00`; rebate MONEY_MAX on a MONEY_MAX gross -> 201 `cost 0.00, rebate 9999999999.99` |
| F5 grade rule | PASS | diesel / propane_lpg / cng / hydrogen / other + E10 labels -> `fuel_grade null`, `fuel_type_used` as sent; e85 + E85 labels -> E85; gasoline -> E10; edit diesel -> gasoline restores E10, back to diesel nulls it, `fuel_type_used: null` restores E10; a rebate-only edit on a diesel blend keeps NULL (stored type used); JSON import with `fuel_type_used diesel` + `fuel_grade E10` -> NULL; an ordinary diesel fill with typed B7 keeps B7 through an edit (no drift) |
| F5 legacy type (F8) | FAIL (MINOR) | see F8 |
| Eval-r2 tests adopted unchanged | PASS | `diff` vs `eval-r2-tests/test_fuel_blending_eval_r2.py` shows only line-wrapping (ruff format); `ast.dump` of both files is identical (`AST identical: True`); 22/22 pass on both legs |
| No existing test weakened | PASS | `git diff --numstat 72405898 9dd2263c`: test files `547 0`, `72 0`, `4 0`, `58 0` (additions only); deletions are all in app code (1, 4, 7 lines, the replaced signatures/docstrings) |

## Findings

### MINOR

- **F8 (C02): the grade rule compares the raw stored `fuel_type_used`.** The edit path
  passes `record.fuel_type_used` straight into `blend_fuel_grade`, which tests membership
  in the lower-case `LABEL_GRADE_FUEL_TYPES`. A pre-T-16 / pre-171 row can hold
  `Gasoline` (migration 171 and `_canonical_fuel_type` both exist because stored labels
  come "in any case"). Adding E10 components to such a fill by edit stores
  `fuel_grade = NULL` instead of E10. Evidence: `test_f5_legacy_capitalised_fuel_type_in_db`
  fails on both legs (`assert None == 'E10'`, fuel_type_used `Gasoline`). No data loss
  (NULL = unknown grade), API input is already canonical, the importer canonicalises.
  Fix in build r2: canonicalise with `normalize_fuel_type` inside `blend_fuel_grade`
  (one line) and keep the eval-r3 test.

### INFO

- **F9 (C21, by inspection):** a single component at `price_per_unit = UNIT_PRICE_MAX`
  and 0.001 L costs 1,000,000.00 after cent rounding, so the gross price per litre is
  1,000,000,000.0000 > UNIT_PRICE_MAX and the request is a 422 even though each typed
  field is in range. Correct (the parent value couldn't be stored), absurd input, no change.

## Ruling: diesel-only vehicle with `fuel_type_used` unset

**Acceptable for v1.** Reasons: `fuel_type_used` is the record's only fuel-type field
(schemas/fuel.py docstring) and it is optional for single-fuel vehicles; upstream doesn't
enforce `GRADES_FOR_FUEL_TYPE` against typed grades either (a user can type E10 on a diesel
vehicle today); pump labels are an ethanol-blending (petrol) feature, and the C18 editor is
the right place to stop the input. Evidence of current behaviour:
`test_f5_gap_diesel_vehicle_with_unset_fuel_type_used_gets_label_grade` passes (vehicle
`fuel_type diesel`, no `fuel_type_used`, E10 labels -> `fuel_grade E10`). Contract wording
added to C02 and C18 (see contract.md "Review r3").

## Files

- `eval-r3-tests/test_fuel_blending_eval_r3.py` (drop into `backend/tests/integration/routes/`;
  24 pass, 1 fails until F8 is fixed), `eval-r3-tests/test_ev3_dialect_probe.py`,
  `eval-r3-tests/ev3run.sh`.

## CT236 cleanup

`docker compose -p mgeval3 down -v --remove-orphans`; removed `/root/mg-eval3`,
`/root/ev3run.sh`, `/root/ev3-*.log`; no mgeval3 network or volume left. `/root` holds only
`mg-base` and `mg-build.log` (Phase 0, left alone). Containers: `mygarage Up 3 hours
(healthy)`, `kind_pare Exited (0)` (pre-existing). `pct config 236` -> `memory: 2048`.
