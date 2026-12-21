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

## [2026-12-20] Generator build r3 (sensor-confirmed tank %)
Planner-of-record first: Isaac approved the evaluator r4 proposal; applied eval-r4.md's
wording to contract.md ("Review r5": C10 rewritten, C05/C06/C07/C09/C13/C18/C04 edits, F9
RESOLVED by owner decision, ruling (b) withdrawn), planning commit 484d7f7d, before code.
Code on feat/fuel-blending c399bf82..c44ec1b5 (4 commits, pushed; origin had not moved):
1. fc5f4532 C07 r5 (F10/F11): reachable = abs(result_pct - target) <= 0.01 in every branch,
   on the rounded result. Plan table unchanged (every row still holds); new unit cases.
2. cfe9fc77 C10 r5 pure chain: no restart guess (computed NULL when fuel is left and the
   previous fill has no effective value; remaining == 0 starts afresh), confirmed value
   overrides and seeds; tank_ethanol_chain -> (effective, computed). F12 is_tank_fill: a
   no-amount missed fill counts only with a sensor value, a tank fuel_type_used
   (gasoline/hybrid/plugin_hybrid/e85/diesel), or type unset on a vehicle with no second
   non-liquid fuel (not PHEV, LPG/CNG/H2/electric bi-fuel).
3. 2aca54cc column + API: fuel_records.tank_ethanol_confirmed_pct NUMERIC(5,2) folded
   into migration 172 (choice: fold, nothing released; upstream/main now has
   172_auth_sessions and 173_two_factor, so C23's renumber to 174 is due at the upstream
   rebase, not done here; the fold is idempotent and a DB stamped with the earlier 172
   shape gets the column at that renumber, new test covers the rerun). 0-100, 2 dp; 422 on
   kWh/propane (create, merged edit, JSON + CSV import). Responses: tank_ethanol_pct,
   tank_ethanol_computed_pct, tank_ethanol_confirmed_pct. Blend-plan current % default:
   sensor -> tank_history -> 422. JSON v11 / CSV v10 carry it ("Tank Ethanol Confirmed
   (%)"), imports back; no version bump: v11/v10 were introduced by this unreleased branch,
   so no released file has those versions without the column. INDEX.md and
   openapi.json/api.generated.ts regenerated (openapi-typescript 7.13.0).
4. c44ec1b5 eval-r4 tests adopted: test_ev4_calc_sweep.py -> tests/unit/services/,
   test_fuel_blending_eval_r4.py -> tests/integration/routes/; dialect probe and ev4run.sh
   left as evaluator tooling.
Contract-driven test changes (C04: allowed because the contract changed, Review r5):
- test_fuel_blend.py TestTankChainNullAndRestart: test_missed_fillup_is_null_then_restarts
  -> ..._and_the_chain_stays_null (3: 50 -> None, 4: 30 -> None);
  test_no_entered_pct_is_null_then_restarts -> ..._and_the_next_stays_null (3: 70 -> None);
  test_partial_without_gauge_is_null_then_restarts -> ..._and_the_next_stays_null
  (3: 30 -> None); test_first_fill_with_fuel_already_in_starts_at_its_own_pct ->
  test_first_fill_with_fuel_already_in_is_null (50 -> None);
  test_restart_on_a_partial_with_a_gauge -> test_partial_with_a_gauge_after_a_null_stays_null
  (85 -> None).
- test_fuel_components.py: test_editing_an_earlier_fill_moves_a_later_one last step (delete
  fill 1: 50 -> None); test_fill_without_entered_pct_is_null_and_the_next_restarts ->
  ..._and_the_next_stays_null (70 -> None); frozen single-fuel dict +2 null keys (C04 list).
- test_ev4_calc_sweep.py: ref_plan reachable on the rounded result (C07 r5); probes flip
  (tolerance asymmetry: distinct pumps now reachable; small tank: worst <= 0.01);
  ref_chain strict by default + confirmed values; restart-count test now also asserts the
  app shows none of the r4 guesses; added a 600-sequence confirmed sweep (with and without
  capacity) and a seeding-coverage check.
- test_fuel_blending_eval_r4.py: out-of-order step (f4 70 -> None, f3 28 -> None, and the
  capacity-restore check moved to f1 = 20); null-triggers test (f3 10 -> None, f5 50 -> None).
Registry/header edits (C04 ii/iii): test_136 list, export column classification (+header,
fuel CSV count 39 -> 40), export schema/JSON coverage, CSV v6 header lists, v10 CSV corpus
header/row (+31.00 expected), test_172 _NEW_COLUMNS. No assertion removed beyond the flips
listed above (numstat: test_fuel_blend 199/17, test_fuel_components 354/4, test_172 40/9,
corpus 5/3, classification 2/1; the deletions are those flips, renames and old literals).
New tests: sensor sequences (null -> confirmed -> computed, override, missed-fill seed,
clear reverts, no capacity), remaining == 0 restarts (full to capacity, gauge 0, 1 mL
short is not), F12 classifier table + PHEV/petrol API cases, 422 bounds/2 dp/kWh/propane,
read-share 403, blend-plan sensor default, F10 via API, JSON/CSV round trip + row errors,
migration rerun on the earlier 172 shape.
CT236 (/root/mg-test, project mgtest, memory 4096 for the runs, restored: memory 2048),
tree md5-verified against git archive of c44ec1b5. Fuel set (SQLite): 2755 passed, 7
skipped. Full SQLite (`pytest tests`): 7 failed / 19746 passed / 879 skipped. PG 16 (ci.yml
pg-migrations path list, in order): 7 failed / 20617 passed / 68 skipped. The 7 on both =
test_url_validation x6 (domain_whitelist_wildcard, valid_oidc_url, http_allowed_for_oidc,
nhtsa_subdomain_wildcard, tomtom_subdomain, idn_domain) + test_is_private_address
fe80::1 (known environment). An earlier PG attempt with a bare `tests` path was discarded:
pytest folds the walk and pg_migration_path_test drops the schema mid-run (1025 errors),
which is why ci.yml lists paths; the runner tears down its stack itself. Mac: ruff format
--check (1442 files already formatted), ruff check (All checks passed!), pyright 0 errors /
1865 warnings (unchanged), authz tripwire no findings (backend/.venv python; system python
can't parse 3.15 syntax). Cleanup: compose down -v, /root/mg-test, runner and logs removed;
live mygarage untouched (Up 7 hours (healthy)). Frontend (C08 UI, C12 editor, C15, C18 incl.
the sensor field, C24 form) not started.

## [2026-12-20] Evaluator r5: sensor-confirmed tank %
Judged feat/fuel-blending c44ec1b5 against Review r5. Feature code APPROVE, no BLOCKER:
independent Fraction references from the contract text agree with the code on 1000 chain
sequences (with and without capacity; confirmed on partial/no-gauge/missed fills, 0 and
100, remaining == 0 exact restarts, 1 mL short stays NULL) + 700 edit/clear/delete
mutations, 2000 calculator cases (reachable == |rounded result - target| <= 0.01 in every
branch, F10/F11) + 3000 tiny tanks, a 26,620-row F12 classifier table; API walks for C06
precedence (tank_history -> sensor -> request -> 422 -> sensor on a missed fill -> restart),
F12 PHEV/LPG missed fills, 422s, read-share 403, JSON + CSV round trip of the sensor column,
migration column type/rerun on both DBs. All generator test flips justified by Review r5
(eval-r4 restore check narrowed, F15 MINOR). F14 MINOR: imports round a > 2 dp sensor
value (bounds-only importer convention). F13 MAJOR: rebase onto upstream/main e0a91b6b
conflicts (INDEX.md at ee09e247, test_response_contract.py COMPUTED_VOCAB at c399bf82), so
the cron would abort and not push; a by-hand resolution keeps a duplicate 172 that the
whole suite passes (SQLite 5766 / PG 6508 passed, only the new eval-r5 numbering guard
fails); renumbered-to-174 probe green (5767 / 6509). Recommend renumber at the rebase, adopt
the guard, gate the cron before force-push. Nothing pushed to feat; throwaway branches
local only. CT236 /root/mg-eval5 (-p mgeval5): feat fuel set 4735 passed 11 skipped
(SQLite), 4747 passed (PG 16, dialect postgresql). Memory 4096 for the runs, restored
memory 2048; stack down -v, mgeval5-test:rebased image and /root/mg-eval5 removed; live
mygarage untouched. Files: eval-r5.md, eval-r5-tests/.

## [2026-12-20] Generator r4: upstream rebase + renumber 174
Fresh clone mg-build5. Rebased feat/fuel-blending (c44ec1b5, on v3.12.1) onto upstream/main
e0a91b6b. Conflicts as eval-r5 predicted: INDEX.md at the first fork commit and at the
sensor commit (regenerated with tools/gen_migration_index.py each time), and
test_response_contract.py COMPUTED_VOCAB at the blend-plan vocabulary commit (kept both
upstream's LoginAuthenticated/LoginChallenge and the fork's BlendPlanInputUsed). The 14 fork
commits became 873ab205..355a9de7.

Renumber (F13), its own commit af8ac965: next free number on upstream at that moment was
174 (upstream tops out at 173_two_factor). `git mv` 172_add_fuel_blending.py ->
174_add_fuel_blending.py and test_172_add_fuel_blending.py -> test_174_add_fuel_blending.py
(stem, test names, docstrings, log lines), "migration 172" -> 174 in models (fuel,
fuel_component, station_ethanol_reading, vehicle), export.py, csv_routes.py,
test_export_schema_version, test_import_compatibility_corpus, test_136 registry comment;
INDEX.md regenerated; no REPLACES. eval-r5 `test_ev5_migration_numbering.py` copied
unchanged into backend/tests/migrations/ (covered by ci.yml's tests/migrations/ PG path, so
test_pg_ci_path holds). The first fork commit's subject still says "(migration 172)";
history not rewritten for a subject line.

F14: implemented the stricter option. `check_confirmed_pct_precision` (schemas/fuel.py)
validates through a pydantic TypeAdapter with the same `decimal_places=2` the API field
uses, so imports and the API agree on every value (12.340 and 1e1 accepted, 12.345 /
0.001 / 99.999 refused); the JSON and CSV importers call it and turn it into a row error
worded with the file's field/header. Commit 589105ba, tests: JSON parametrized + CSV parity
with the API on 8 values. Consequence for the evaluator: the unmodified eval-r5
`TestRoundTrip::test_csv_import_rejects_bad_sensor_values` now fails on its
`stored["12.345"] == [12.35]` line (it encodes the old bounds-only behaviour; the import now
refuses the row). Not edited; reported. Its JSON twin accepts either outcome and passes.

F15: eval-r4 `test_edit_delete_insert_out_of_order` asserts the full
{f4: None, f3: None, f1: 20} after restoring the capacity (4ad4e7e7). No eval-r*-tests
reference file edited.

openapi.json regenerated (78ca4014): upstream #342 dropped the HTTPBearer scheme, the fork's
three ethanol-reading routes still carried it; api.generated.ts unchanged.

Feat SHAs (upstream/main e0a91b6b..78ca4014): 873ab205 65da5e72 6aaec024 088d9942 ebb4dd72
b0191f63 cec0b44e 47c6297b 4cce3773 31889f05 4b9bb4fa ef64ce6f 1fea20e5 355a9de7 af8ac965
589105ba 4ad4e7e7 78ca4014. All earlier feat SHAs in these docs refer to the pre-rebase
branch.

Tests, CT236 /root/mg-test (git archive of 78ca4014, 0 AppleDouble files), project mgtest,
throwaway image mgtest-test:rebased built from the rebased Dockerfile.test (pyotp), ci.yml
pg-migrations-pytest-path list in order, one DB at a time, memory 4096 for the runs:
SQLite 7 failed / 19872 passed / 936 skipped; PG 16 7 failed / 20745 passed / 63 skipped
(test_174 PG legs ran, numbering guard passed). The 7 on both are the known environment
failures: test_url_validation x6 (domain_whitelist_wildcard, valid_oidc_url,
http_allowed_for_oidc, nhtsa_subdomain_wildcard, tomtom_subdomain, idn_domain) +
test_is_private_address fe80::1; same set as before the rebase, so no clean-upstream
baseline run was needed. Informational: unmodified eval-r5 migration/sweep/API files on
SQLite: 1 failed (the F14 line above) / 1738 passed / 1 skipped. Mac: ruff format --check
1464 files formatted, ruff check clean, pyright (--pythonpath .venv/bin/python) 0 errors /
1876 warnings, authz tripwire no findings. Memory restored: `pct config 236` -> memory 2048.
Cleanup: stack down -v, mgtest-test:rebased removed, /root/mg-test and runner/logs removed;
live mygarage untouched (Up 8 hours (healthy)).

Push: `git push --force-with-lease=feat/fuel-blending:c44ec1b5 origin feat/fuel-blending`
was BLOCKED by Hermes' unattended-approval gate (force push). Not worked around. The rebased
head is on the new side branch `rebase/feat-fuel-blending` = 78ca4014 (normal push);
origin/feat/fuel-blending is still c44ec1b5. To finish: from a checkout of the side branch,
`git push --force-with-lease=feat/fuel-blending:c44ec1b5 origin
78ca4014:refs/heads/feat/fuel-blending`, then delete the side branch. Cron f4e89c9dfcb7 was
paused per eval-r5 (not re-checked here); keep it paused until that push, or it rebases the
old branch again.

