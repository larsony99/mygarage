# Fuel blending: contract (generator draft r1, awaiting evaluator)

Status: generator draft r1, grounded in map.md. Evaluator pushes back next; nothing is
built until this converges and Isaac answers the open decisions. IDs C01-C16 keep the
planner draft's meaning; C17-C19 are new.
Notation: E% = ethanol percent by volume, 0-100. All volumes stored in litres; "gal" means
the user's gallon flavour via the existing volume adapter. New backend tests go in
existing dirs (map.md section 12) so ci.yml's PG path list need not change. `pytest X`
means `cd backend && uv run pytest X` (SQLite) and the docker-compose.test.yml stack for
the PG leg (command in map.md section 12).

## Data model

- C01 A fill-up stores 0..N components in new table `fuel_record_components` (liters > 0,
  price_per_unit per litre, cost, fuel_grade, ethanol_pct 0-100 with 2 dp, ethanol_source
  in tester|label|assumed). The API accepts/returns `components: []` on create, update,
  get, list. Validation rejects pct outside 0-100, liters <= 0, unknown source or grade
  with 422. Verify: `backend/tests/integration/routes/test_fuel_components.py` (create with
  2 and 3 components, get, list, 422 cases).
- C02 With components, the service sets parent `liters = sum(liters_i)`,
  `cost = sum(cost_i) - rebate`, `price_per_unit = sum(cost_i)/sum(liters_i)` (4 dp),
  `price_basis='per_volume'`, `fuel_grade=NULL`; client-sent parent totals are ignored.
  Verify: test_fuel_components.py asserts each field on a hand-computed E85+E10 case, with
  and without a rebate.
- C03 Blend E% of a fill-up = sum(liters_i * pct_i) / sum(liters_i), exposed as
  `blend_ethanol_pct` (2 dp) on FuelRecordResponse; NULL when the fill has no components.
  Verify: pure-function cases in `backend/tests/unit/services/test_fuel_blend.py` + the
  response field in test_fuel_components.py.
- C04 Single-fuel unchanged. A fill-up created, read, edited, exported or imported without
  `components` produces the same DB row and the same API/CSV/JSON values as upstream; the
  only differences are additive keys (`components: []`, `blend_ethanol_pct: null`,
  `tank_ethanol_pct`, `tank_level_before_pct: null`) and the version bumps in C13. The
  migration modifies no existing row. Verify: (a) whole existing suite green, with edits
  only to the export coverage/version tests named in C13; (b)
  `test_fuel_components.py::test_single_fuel_payload_unchanged` compares a single-fuel
  create/get with a frozen expected dict; (c) C05's test checks a pre-seeded fuel row is
  identical after upgrade.
- C05 Migration `172_add_fuel_blending.py` creates `fuel_record_components` and
  `station_ethanol_readings`, adds `vehicles.fuel_tank_capacity_liters` and
  `fuel_records.tank_level_before_pct`; FATAL=True; idempotent (second run is a no-op);
  follows the README rules (inspect(), dialect-aware DDL). It ships a real
  `downgrade(engine)` that drops both tables and both columns (indexes first), so
  upgrade then downgrade leaves the table/column/index sets equal to the pre-172 schema on
  SQLite and PostgreSQL. Upstream migrations are forward-only and the runner never calls
  downgrade; this is a fork guarantee exercised by tests. Verify:
  `backend/tests/migrations/test_172_add_fuel_blending.py` with `engine_for_migration`
  (both legs): upgrade, idempotent rerun, FK cascade by deleting the parent fill-up and the
  address-book entry, downgrade, reflected schema equals baseline. The PG leg must run, not
  skip: paste the docker-compose.test.yml output into the eval round.
- C17 ORM: `FuelRecord.components` ordered by position, cascade delete-orphan, eager
  (selectin) so async responses never lazy-load. Update with `components` replaces the set;
  update without the key leaves components untouched; deleting the fill-up (or the
  vehicle) deletes its components. Verify: test_fuel_components.py (replace, omit, delete,
  vehicle delete).

## Calculator

- C06 Pure function `plan_fill_to_full(cap_l, current_l, current_pct, pump_a_pct,
  pump_b_pct, target_pct)` in `backend/app/services/fuel_blend.py`: Fill = cap - current,
  A = (cap*T - current*current_pct - Fill*B%) / (A% - B%), B = Fill - A. Exposed via
  `POST /api/vehicles/{vin}/fuel/blend-plan`; cap defaults to the vehicle's
  `fuel_tank_capacity_liters`, current % to the C09 tank %, pump A/B % to C12. Matches hand
  calculations within 0.38 L (0.1 gal) on >= 10 fixed cases incl. empty, half and
  near-full tank, target equal to current %, and pumps passed in either order.
  Verify: table-driven cases with hand-written expected litres in test_fuel_blend.py;
  route test in test_fuel_components.py.
- C07 Unreachable: if A < 0, A > Fill, A% == B% or Fill <= 0, the result is
  `reachable: false` with `closest_pct` and the volumes giving it (all A or all B, clamped
  to 0..Fill); never a negative volume. Verify: test_fuel_blend.py (target above A%,
  below B%, equal pumps, already-full tank).
- C08 Units: request and response carry litres; the UI converts with the existing volume
  adapter (`adapterFor(units,'volume')`), honouring US vs imperial gallons. Verify:
  `frontend/src/components/__tests__/BlendCalculator.test.tsx` renders for a gal user and
  an L user and both send the same canonical request; `bun run validate:units` and the
  units-manifest gate pass.

## Tank tracking

- C09 Tank E% after each fill is computed on read by a pure function over the vehicle's
  fills in `economy_sequence` order: remaining = cap - fill_liters for a full fill, or
  `tank_level_before_pct/100 * cap` for a partial fill; new% = (remaining*prev% +
  sum(liters_i*pct_i)) / (remaining + sum(liters_i)). A single-fuel fill's E% follows Open
  decision 2. Exposed as `tank_ethanol_pct` on FuelRecordResponse. Verify: 3-to-5-fill
  sequence cases in test_fuel_blend.py, hand-computed, within 0.1 percentage point.
- C10 The chain is unknown (NULL) after: a missed_fillup, a partial fill without
  `tank_level_before_pct`, a fill whose E% is unknown, or a vehicle without tank capacity.
  It becomes known again only at a fill whose remaining volume is 0 (fill equals capacity),
  or in the calculator when the user types a current tank %. Verify: test_fuel_blend.py.

## Station ethanol log

- C11 Table `station_ethanol_readings`, per AddressBook entry and fuel_grade, with read_on
  date, ethanol_pct, source (tester|label|assumed), notes, created_by. Routes under
  `/api/address-book/{id}/ethanol-readings`: GET (newest first by read_on, then id), POST,
  DELETE; 404 for a missing entry; household-visible like the address book. Deleting the
  station deletes its readings. Verify:
  `backend/tests/integration/routes/test_station_ethanol_readings.py`.
- C12 The calculator's pump A/B % and the components editor's E% and source pre-fill from
  the newest reading for (station, grade); the user can overwrite. Verify:
  `frontend/src/components/__tests__/FuelComponentsEditor.test.tsx` (mocked readings) and
  the blend-plan default in test_fuel_components.py.

## Compatibility and quality

- C13 Existing surfaces keep working. Full backup/restore (DB snapshot) carries the new
  tables. Vehicle JSON export nests `components` per fuel record, JSON_SCHEMA_VERSION
  10 -> 11; v10 and v11 files both import, and a v11 round trip restores components. CSV
  keeps one row per fill with totals plus `blend_ethanol_pct` and `tank_level_before_pct`
  columns, CSV_SCHEMA_VERSION 9 -> 10. Fuelio, Drivvo, Telegram `/fuel` and the webhook
  still create single-fuel rows. StationFuelStats and the homepage widget keep their shape.
  Verify: update `tests/integration/routes/test_export_json_coverage.py`,
  `test_export_schema_coverage.py`, `test_export_schema_version.py` literals; add
  `tests/integration/routes/test_import_json_fuel_components.py` (v10 + v11 round trip);
  these pass unedited: `test_import_third_party.py`,
  `tests/unit/services/test_telegram_fuel_commands.py`, `test_widget*.py`,
  `test_address_book_fuel_stats.py`, `tests/unit/test_restore_at_startup.py`.
- C14 Economy/MPG: a blended fill's L/100km equals the same fill logged single-fuel with
  the same total litres (economy_periods untouched). Verify: test_fuel_components.py
  compares `l_per_100km` for both on a fixed 3-fill sequence; `git diff upstream/main --
  backend/app/services/fuel_service.py` shows no change to `economy_periods`.
- C15 i18n: every new UI string is a key in `frontend/src/locales/en/` (fuel strings in
  `forms.json`); other locales fall back to English; `bun run validate:translations`
  passes (no hardcoded strings). Verify: command output in the eval round.
- C16 Gates: `ruff format --check . && ruff check .`, pyright strict, full backend pytest
  (SQLite and PG), `bun run lint && bun run type-check && bun run test:run`,
  `bun run generate:api` leaves the committed `openapi.json`/`api.generated.ts` unchanged,
  units-manifest gate, Playwright e2e. Verify: `bin/ci-check --all` on a docker host, or a
  green fork CI run on feat/fuel-blending (link in the eval round).
- C18 UI uses `src/components/ui/` primitives and theme tokens only. The blend editor is
  off by default, so the single-fuel form looks and tabs exactly as today. Verify: existing
  `FuelRecordForm.*.test.tsx` pass unedited + manual screenshot of the default form on CT236.
- C19 Manual end to end on CT236: log an E85 + E10 fill, see blend % and tank %, add a
  station reading, open the calculator and get a split, export JSON, re-import into a
  scratch vehicle. Verify: manual step, screenshots referenced in log.md.

## Open decisions (need Isaac)

1. Partial fills: should v1 also answer "I'm putting in $40 (or 5 gallons), what split?",
   or only "fill to full"? Default if no answer: fill to full only; fixed-dollar later.
2. When a fill-up has no measured ethanol % (plain E10 pump, no tester), should the app
   assume the label number (E10 = 10%, E85 = a number you pick, e.g. 70%) so the tank %
   keeps going, or mark the tank % unknown until a measured fill?
3. Upstream asks for a GitHub Discussion before a feature PR. Post one now (so the
   maintainer can shape it before we build), or build first and propose with screenshots?
