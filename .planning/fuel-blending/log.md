# Log

## [2026-12-20] Planning started
Isaac approved starting fuel blending. Created feat/fuel-blending from upstream/main
(v3.12.1) and this planning branch. Wrote plan.md and draft contract.md from the
2026-12-17 planning conversation plus an initial look at FuelRecord and AddressBook.

## [2026-12-20] Generator r1: map + contract
Read upstream/main @ 8b8bddf8 (v3.12.1). Wrote map.md (file/line map of FuelRecord, schemas,
fuel_service/ingest, stations, economy consumers, export/backup, importers, Telegram, widget,
form, units, i18n, migrations, tests/CI, CONTRIBUTING) and rewrote contract.md as C01-C19
with a verification per item plus 3 open decisions.
Key findings: economy and every analytics/widget consumer read only fuel_records.liters, so
keeping parent totals = sum of components leaves them untouched; migrations are a custom
runner (not Alembic), next is 172, and upstream migrations are forward-only (runner never
calls downgrade), so C05's reversible downgrade is fork-side and test-only; no vehicle fuel
tank capacity or gauge level exists yet; no ethanol % concept exists (E85/E10 are labels).
Recommended model: fuel_record_components child table + station_ethanol_readings on
address_book + vehicles.fuel_tank_capacity_liters + fuel_records.tank_level_before_pct;
tank % computed on read.
Task C: backend tests do not run natively on this Mac: pytest segfaults importing
pymupdf/_mupdf.so under Homebrew Python 3.15.2; Docker daemon not running. Use the
docker-compose.test.yml stack or a Linux host. No implementation code; feat/fuel-blending
not touched.

## [2026-12-20] Evaluator r1: contract review
Map vs upstream/main 8b8bddf8: 36 CONFIRMED, 3 WRONG (line refs, test count, economy_sequence unfit for tank order), 5 omissions (no E0/E15, CSV corpus, parity/INDEX/pre-state migration tests, tripwire, shared CSV version).
Contract edited: 2 BLOCKER + 9 MAJOR fixed; C05 real downgrade replaced by additive-only + old-image + backup rollback; C20-C24 added; open decisions kept at 3, #2 sharpened.
Verdict APPROVE for implementation once Isaac answers or accepts the 3 defaults (eval-r1.md).

## [2026-12-20] Generator build r1
Built the decision-independent backend slice on feat/fuel-blending (8b8bddf8..72405898,
4 commits, pushed; origin had not moved, so no rebase was needed; upstream/main is at
f7424363 with no new migration, so 172 is still free):
1. ee09e247 migration 172 + models: fuel_record_components, station_ethanol_readings,
   vehicles.fuel_tank_capacity_liters, fuel_records.tank_level_before_pct,
   ETHANOL_PUMP_LABELS; INDEX.md; test_172.
2. d685e2f7 components on create/update/get/list, server totals (C02), blend %, C17
   edit semantics, tank capacity + gauge fields; fuel_blend.py; tests; regenerated types.
3. 7271b1af station ethanol readings routes (C11) incl. ?newest=true lookup; regenerated types.
4. 72405898 JSON v11 / CSV v10 export and v11 import with recompute (C13).
Tests on CT236 (separate /root/mg-test, compose project mgtest; live /opt/mygarage untouched;
memory raised to 4096 for the run and set back to 2048): full CI path list on PG
17987 passed / 8 failed / 63 skipped, SQLite 17117 passed / 8 failed / 933 skipped. One
failure in each (test_import_service_visits CSV version literal) was fixed after the run
started and that file re-passed on both legs. The other 7 (test_url_validation x6 DNS,
test_is_private_address fe80::1) fail identically on a clean v3.12.1 checkout in CT236:
environment, not this change. A first PG run with both legs in parallel was OOM-killed
(exit 137) and rerun alone. ruff format/check clean, pyright 0 errors, authz tripwire no
findings, openapi.json/api.generated.ts regenerated (generator deterministic on base).
Frontend gates not run (no bun on this Mac; no frontend source changed).
Contract notes for the evaluator (contract.md not edited):
- C04 says only the C13-named export tests may change. Not achievable: the CSV/JSON
  version bump and new columns also move literals in test_export_csv_v6_units,
  test_import_export_zero, test_import_plugin_fill_label, test_insurance_import_export,
  test_import_service_visits and test_export_column_classification, and new model
  columns/fields must be registered in test_136 ADDED_AFTER_136, _money_names
  MONEY_COLUMNS, test_money_input_bounds CASES and test_update_null_contract. All edits are
  registrations or version literals; no assertion was weakened.
- station_ethanol_readings.created_at has no server default: test_134 fails on any new
  func.now() column (PG session-zone repair), so it is app-written (utc_now) like the
  APP-ALWAYS columns.
- C24 "gal input converts" is a frontend concern (API is litres only).
- ethanol_pct without ethanol_source is a 422 too (contract: source required when pct set).
- JSON backup numbers are floats (existing _json_value convention), so components
  export as numbers, not strings.

## [2026-12-20] Evaluator r2: build review
Reviewed feat/fuel-blending 8b8bddf8..72405898 (41 files) against C01-C24 and the 13
modified existing test files. Ran on CT236 in an isolated stack (/root/mg-eval, project
mgeval; live /opt/mygarage untouched; memory 4096 for the runs, restored to 2048):
full CI path list SQLite 10 failed / 17132 passed / 938 skipped, PG 9 failed / 18003
passed / 68 skipped = the 7 environment failures (confirmed identical on clean v3.12.1:
wildcard DNS resolves *.example.com to 10.69.20.7, plus fe80::1) + eval findings.
test_172 ran on the PG leg (not skipped). A cross-version script ran 172 on the real
v3.12.1 schema (64 tables) and then v3.12.1 ORM code on the migrated DB, OK on both DBs.
ruff and the authz tripwire clean.
Verdict REVISE: no BLOCKER; MAJOR F1 (component litres bypass the 9999.999 parent cap, and
that row's own JSON export fails to import) and F2 (computed parent cost past MONEY_MAX is
stored on SQLite; PG 422s only through DB overflow). Fix both in fuel_blend.blend_totals.
All 5 generator disputes accepted; contract.md edited (C01, C02 bounds, C04(a), C11, C13,
C24) with a "Review r2" section. 22 adversarial tests + runners in eval-r2-tests/
(19 pass; 3 fail on SQLite, 2 on PG, all from F1/F2). Cleaned up mgeval and the
generator's /root/mg-test, /root/mg-test2, mgtest logs and run scripts.

## [2026-12-20] Generator fix r2
Fixed evaluator r2 findings on feat/fuel-blending (72405898..9dd2263c, 2 commits, pushed;
no schema/OpenAPI change):
- F1/F2: fuel_blend.blend_totals (shared by create, edit and JSON import) raises when the
  computed litres pass 9999.999, the gross passes MONEY_MAX (checked before the rebate, so
  a rebate can't net an oversize gross back under) or the gross price per litre passes
  UNIT_PRICE_MAX. The service answers 422 (edit stays atomic), the importer a row error;
  no reliance on the PG numeric-overflow handler.
- F5 (MINOR, decided per C02 "fuel_type_used ... stored as sent"): the uniform pump-label
  grade is set only when fuel_type_used is unset or a petrol-family type (the
  GRADES_FOR_FUEL_TYPE entries that list E5/E10/E85: gasoline, hybrid, plugin_hybrid, e85).
  Diesel, LPG, CNG, hydrogen, electric -> fuel_grade NULL, fuel_type_used kept. Also on edit
  and import.
- Tests: eval-r2 test_fuel_blending_eval_r2.py adopted as is into
  backend/tests/integration/routes/ (covered by ci.yml's tests/integration/ path); new unit
  cases (TestParentBounds, TestGradeAndFuelType) in test_fuel_blend.py; edit-path bounds
  (422 + unchanged) and diesel/gasoline/edit-to-diesel grade tests in
  test_fuel_components.py; 3 bounds rows in test_import_json_fuel_components.py.
CT236 (/root/mg-test, project mgtest, memory 4096 for the runs, restored to 2048), full CI
path list one leg at a time: SQLite 7 failed / 17159 passed / 938 skipped; PG 16
7 failed / 18029 passed / 68 skipped. The 7 on both = test_url_validation x6 +
test_is_private_address fe80::1 (known environment). Mac: ruff format --check (1438 files
already formatted), ruff check (All checks passed!), pyright 0 errors (1865 warnings).
Cleanup: compose down -v, /root/mg-test and logs removed; live mygarage untouched.
Note: the grade rule keys only on fuel_type_used; a single-fuel diesel vehicle that leaves
fuel_type_used unset still gets a label grade (the vehicle's fuel_type isn't consulted).

## [2026-12-20] Evaluator r3: fix verification
Verified generator fix r2 (feat/fuel-blending 72405898..9dd2263c) on CT236 (/root/mg-eval3,
project mgeval3, memory 4096 for the runs, restored to 2048), one DB at a time, a dialect
probe proving each leg (EV3-DIALECT=sqlite / postgresql). 25 new adversarial tests in
eval-r3-tests/ (exact 9999.999 accepted + round trip, 9999.9995 422, edit atomic, tampered
JSON row error with no orphans, MONEY_MAX exact accepted, +0.01 422 with the app's own
message, gross checked before rebate, price/L cap, rebate == gross, grade rule on every
fuel type, edit and import). Fuel set (generator 4 files + eval_r2 + eval_r3): SQLite and
PG each 1 failed / 164 passed, 0 "Numeric overflow" log lines; wider fuel/import/export
run 1 failed / 1348 (SQLite), 1346 (PG) passed. The one failure is eval-r3
test_f5_legacy_capitalised_fuel_type_in_db = new MINOR F8 (stored `Gasoline` compared raw,
grade NULL on edit). INFO F9: UNIT_PRICE_MAX at 0.001 L 422s after cent rounding (correct).
Eval-r2 file adopted unchanged (ruff wrapping only, AST identical); fix commits add test
lines only (numstat 0 deletions in tests). Ruled the diesel-vehicle/unset fuel_type_used
gap acceptable for v1; contract C02 (grade rule + canonical comparison) and C18 (no pump
labels on non-petrol) updated, "Review r3". Verdict APPROVE for the decision-independent
slice; F8 to fix in build r2. Cleaned mgeval3 stack, /root/mg-eval3, logs and runner.

## [2026-12-20] Generator build r2 (calculator + tank %)
Planner-of-record first: recorded Isaac's 3 decisions as RESOLVED in contract.md (Review
r4: C06 fill-to-full only, C09 entered E% used as is, C10 rewritten; partial/fixed-amount
split parked in plan.md Backlog), planning commit b478805a, before any code.
Code on feat/fuel-blending 9dd2263c..c399bf82 (4 commits, pushed; origin had not moved):
1. 14154538 F8: blend_fuel_grade canonicalises fuel_type_used (normalize_fuel_type); an
   unrecognised non-blank type gets no grade, blank counts as unset. eval-r3 test file
   adopted into tests/integration/routes/ (ruff wrapping only); dialect probe and runner
   left as evaluator tooling.
2. dd8a5ebc pure math in fuel_blend: plan_fill_to_full (C06/C07/C21) and the tank chain
   tank_ethanol_pcts (C09/C10) with 43 new unit cases (19-row hand-computed table).
3. 4007676a tank_ethanol_pct on every fuel read (column-level selects, recomputed on read)
   and POST /api/vehicles/{vin}/fuel/blend-plan (services/blend_plan.py; read gate +
   `# tripwire: read-only`; newest_reading moved there from the readings route);
   openapi.json/api.generated.ts regenerated.
4. c399bf82 registers BlendPlanInputUsed.source in test_response_contract COMPUTED_VOCAB
   (registry edit, C04(iii)); found by the first full SQLite run.
Planner rulings in r4 the evaluator should check: (a) no-E% fill and partial-without-gauge
are NULL (nothing to carry) besides the owner's two named cases; (b) the chain restarts at
the next fill at that fill's own E% rather than staying NULL; (c) closest_pct == result_pct
in every branch (contract C06 wording adjusted); (d) liquid fills = liters > 0 or a
missed fill that isn't kWh/propane.
CT236 (/root/mg-test, project mgtest, memory 4096 for the runs, restored to 2048), full CI
path list, one leg at a time: SQLite 7 failed / 17266 passed / 938 skipped (a first run
before commit 4 had 8: + test_every_vocabulary_field_is_accounted_for); PG 16 7 failed /
18136 passed / 68 skipped. The 7 = test_url_validation x6 + test_is_private_address
fe80::1 (known environment). Tree on CT236 md5-verified identical to c399bf82. Fuel set
alone: 243 passed. Mac: ruff format --check (1440 files already formatted), ruff check
(All checks passed!), pyright 0 errors / 1865 warnings, authz tripwire no findings.
Cleanup: compose down -v, /root/mg-test, runner and logs removed; live mygarage untouched
(Up 4 hours (healthy)). Frontend (C08 UI, C12 editor, C15, C18, C24 form) not started.


## [2026-12-20] Evaluator r4: calculator + tank %
Evaluated feat/fuel-blending 9dd2263c..c399bf82 (fresh clone, no feat commits). Verdict:
CHANGES REQUIRED, contract first. Calculator + blend-plan endpoint APPROVE: 1200-case
randomized sweep matches an exact-rational reference bit for bit (volumes, result, reachable;
parts sum exactly, no negatives); permissions (owner/read/write 200, unrelated 403/404, no
auth 401, reader cannot write), newest reading per label (same-day tie, other label/station
ignored, fallback on delete), gauge units and 422s all pass. Tank chain matches C09/C10 text
on 600 random sequences and on API edit/delete/insert/re-date/same-date sequences, but the
C10 restart rule is a guess (F9 MAJOR). Rulings: (a) upheld, (b) rejected, (c) upheld,
(d) upheld with F12. MINORs F10 (reachable tolerance asymmetry), F11 (tiny-tank reachable
off target), F12 (no-amount missed fill on PHEV/LPG breaks chain). Owner input mid-round:
the flex-fuel sensor confirms the tank % after a fill; eval-r4.md proposes C05/C06/C10/C13/C18
wording for an optional per-fill tank_ethanol_confirmed_pct (overrides and seeds; chain
resumes only at a confirmed value or an empty-tank fill), pending Isaac's OK, not implemented.
CT236 /root/mg-eval4 (-p mgeval4): fuel set 2089 passed on SQLite and PG 16 (dialect probe
postgresql); wider fuel/import/export/schemas 5936 passed 4 skipped (SQLite), 5934 passed 6
skipped (PG); tripwire no findings. Test-file numstat additions only (3 deleted lines =
docstrings/import). c399bf82 registry edit legitimate. Memory 4096 for runs, restored to
2048 after a vzdump lock cleared; stack down -v, /root/mg-eval4 removed; live mygarage
untouched. Files: eval-r4.md, eval-r4-tests/.
