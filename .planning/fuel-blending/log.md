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
