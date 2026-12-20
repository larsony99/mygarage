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
