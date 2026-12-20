# Fuel blending: code map (generator r1)

Read from upstream/main @ 8b8bddf8 (v3.12.1, "chore: release v3.12.1"); feat/fuel-blending
is identical to it. Paths are relative to the repo root. Line refs are for that commit and
will drift as the daily rebase moves; re-grep before trusting a number.

## 1. FuelRecord model and schemas

- `backend/app/models/fuel.py:26-131` `FuelRecord`, table `fuel_records`. One row per fill-up.
  - Volume: `liters` ScaledNumeric(9,3) (:44). Propane `propane_liters` (:45), `kwh` (:48).
  - Money: `cost` ScaledNumeric(12,2) (:57) is NET of `rebate` (:61); `price_per_unit`
    ScaledNumeric(13,4) (:62) with `price_basis` String(12) (:64, migration 053).
  - Fuel identity: `fuel_type_used` (:67, FuelTypeEnum, shown only when the vehicle has
    `fuel_type_secondary`, e.g. flex), `octane`/`octane_scale` (:71/:75), `diesel_grade`
    (:76), `fuel_grade` (:80, EN 16942 label E5/E10/E85/..., migration 144).
  - Flags: `is_full_tank` (:81, default True), `missed_fillup` (:82), `is_hauling` (:83).
  - Station: `station_address_book_id` FK address_book ON DELETE SET NULL (:94) +
    `station_name_freetext` (:97).
  - No relationships besides `vehicle` (:115). Vehicle side: `backend/app/models/vehicle.py:214`
    `fuel_records` cascade="all, delete-orphan".
- No fuel tank capacity anywhere. `vehicles` has `def_tank_capacity_liters` (vehicle.py:173)
  and `oil_capacity_liters` (:176) only; `fuel_records.tank_size_kg` is propane bottles.
  Blend calculator and tank tracking need a new `vehicles.fuel_tank_capacity_liters`.
- No gauge/tank-level field on a fill-up.
- Schemas `backend/app/schemas/fuel.py` (1014 lines): module-level validators reused by
  importers (`_validate_fuel_grade` :131, `_validate_fuel_type_enum` :67, ...),
  `check_reading_and_amount` :221, `FuelRecordBase` :256 (`liters` :279, `cost` :315,
  `price_per_unit` :319, `fuel_grade` :356, `is_full_tank` :361, station :369),
  `FuelRecordCreate` :439 (model validator `_require_odometer_and_fuel_amount` :528),
  `FuelRecordUpdate` :591 (all optional, partial update), `FuelRecordResponse` :777,
  `FuelRecordListResponse` :923, `FuelReceiptDraft` :984.
- Enums `backend/app/constants/fuel.py`: `FuelTypeEnum` :40 (has `E85="e85"`),
  `FuelGradeEnum` :61 (E5/E10/E85/B*/XTL/H2/CNG/LPG/LNG), `GRADES_FOR_FUEL_TYPE` :101.
  Stored as strings, validated in Pydantic, no DB CHECKs (module docstring :8-10).

## 2. fuel_service and fuel_ingest

- `backend/app/services/fuel_service.py` (1396 lines)
  - `calculate_l_per_100km` :133 and `economy_periods` :390: the single source of truth for
    per-record, vehicle average, dashboard, analytics and widget economy (docstring :391-406).
    It sums `record.liters` between full-tank endpoints (:419-421). So economy only needs
    `fuel_records.liters` to stay the fill-up total.
  - `compute_full_tank_economy` :452, `average_l_per_100km` :468, hours economy :190/:600.
  - `FuelRecordService` :790: `list_fuel_records` :836, `get_fuel_record` :915,
    `create_fuel_record` :937 (one outer transaction: station resolve, insert, odometer sync,
    DEF sync; pops form-only keys such as `one_time_visit`, `def_fill_level` from
    `record_dict` before `FuelRecord(**record_dict)` at ~:997, which is where a
    `components` list would be popped), `update_fuel_record` :1100, `delete_fuel_record` :1334.
  - Responses built by `build_fuel_response` :88 / `_fuel_response` :111 (AsyncSession, so a
    new relationship must be eager-loaded with selectinload or lazy="selectin", else
    MissingGreenlet).
- `backend/app/services/fuel_ingest.py` (240 lines): webhook + Telegram create path.
  `WebhookFuelPayload` :66 (single `liters` :79), `create_fuel_record` :187. Single-fuel only.
- `backend/app/services/fuel_side_effects.py:26` odometer sync after flush.

## 3. Stations

- Stations are `AddressBookEntry` rows (`backend/app/models/address_book.py:16`, table
  `address_book`). Household-global: no user_id column. Gas station test is
  `backend/app/utils/gas_station.py` (`poi_category=='gas_station'` OR category "Gas Station").
  `poi_metadata` Text JSON blob (:60) exists but is untyped; do not hang readings there.
- Fill-up link resolution: `backend/app/utils/fuel_station_sync.py:24 resolve_fuel_station`
  (pick, one-time freetext, or auto-create a gas_station entry).
- Per-station stats: `backend/app/schemas/address_book.py:124 StationFuelKind`, `:136
  StationFuelStats`, attached on `AddressBookEntryResponse.fuel_stats` :170. Computed in
  `backend/app/routes/address_book.py:94 _station_fuel_stats` from `fuel_records`
  (kind from kwh/propane/`fuel_type_used`, quantity `liters`). Test:
  `backend/tests/integration/routes/test_address_book_fuel_stats.py`.
- Precedent for station-scoped sub-resources: `backend/app/routes/fuel_prices.py:32`
  `address_book_fuel_prices_router` under `/api/address-book/{id}/fuel-prices`, consumed by
  `frontend/src/hooks/queries/useFuelPrices.ts:27` and shown by
  `frontend/src/components/FuelPriceHint.tsx` in the fill-up form (prefill pattern to copy
  for "newest ethanol reading pre-fills").

## 4. Economy / analytics consumers of fuel volume

All read `FuelRecord.liters` (and `cost`, `price_per_unit`) only:
- `backend/app/services/analytics_service/fuel.py:57` pandas economy (:91 liters), :121
  hours, :201 propane, monthly price :251-259.
- `backend/app/services/analytics_service/dataframes.py:72,140`.
- `backend/app/routes/dashboard.py:128-136` (economy_periods).
- `backend/app/services/widget_aggregation.py` (homepage widget, docstring :1-21; economy via
  `economy_periods`, :46-49, :291-307). Routes `backend/app/routes/widget.py`, schemas
  `backend/app/schemas/widget.py`. Tests `tests/integration/routes/test_widget*.py`.
- `backend/app/services/report_service.py:480-490` (PDF report volume cell).
Conclusion: if `fuel_records.liters/cost/price_per_unit` stay the fill-up totals, every
consumer is unchanged with zero code edits.

## 5. Export, backup, restore

- Full backup `backend/app/services/backup_service.py`: SQLite file snapshot (:159) or
  `pg_dump` (:182). New tables are included automatically. Restore is staged file swap
  (`backend/app/services/restore_staging.py`), schema-agnostic; migrations run at next boot.
- Per-vehicle CSV `backend/app/routes/export.py:667 export_fuel_records_csv` (:758 liters,
  :765 price, :778 grade, :779 station id). Per-vehicle JSON `:1452 export_vehicle_json`,
  fuel section :1754 via `_json_columns(r, _FUEL_JSON_EXCLUDE)` (:270). Versions
  `CSV_SCHEMA_VERSION="9"`, `JSON_SCHEMA_VERSION="10"` (:143-144).
- Guard tests that WILL fail on schema change (good, they force export decisions):
  `tests/integration/routes/test_export_json_coverage.py` (every model column exported or
  excluded), `test_export_schema_coverage.py` (CSV), `test_export_schema_version.py`
  (hand-written version literals).
- JSON import `backend/app/routes/import_data/vehicle_json.py` sections tuple :175, fuel
  import :947-1030 (v2 gallons / v3 liters). Address book itself is not in the vehicle JSON
  (only `station_name`), so station readings only travel in the full backup.

## 6. Fuelio / Drivvo importers

- Parsers `backend/app/services/import_adapters/fuel_csv.py` (Fuelio, Drivvo, Tesla; detect
  :174-185, `parse_fuelio` :189). Rows are dicts with `liters`, `price_per_unit`, `cost`.
- Route glue `backend/app/routes/import_data/third_party.py` (:209 dedupe on liters, :268/:297
  create), shared builder `backend/app/routes/import_data/_fuel.py` (:224).
- Tests `tests/integration/routes/test_import_third_party.py`, `test_import_fuel_def_fidelity.py`.
- Both produce single-fuel rows; nothing needed except "still no components".

## 7. Telegram fuel command

- `backend/app/services/telegram_fuel_commands.py`: `parse_fuel_command` :82
  (`/fuel <vin|nickname> <odometer>[km|mi] <volume>[L|gal|kWh] [price] [cost]`),
  `build_payload` :120, `handle_message` :184 -> fuel_ingest. Poller
  `backend/app/services/telegram_poller.py`. Tests `tests/unit/services/test_telegram_fuel_commands.py`,
  `test_telegram_poller.py`. Single-fuel; leave as is in v1.

## 8. Frontend fill-up form and where the calculator lives

- `frontend/src/components/FuelRecordForm.tsx` (2388 lines, react-hook-form + zod
  `frontend/src/schemas/fuel.ts`): form :1695, volume field `liters` :1838 (unit via
  `UnitFormatter.getVolumeUnit`), `FuelPriceHint` :1874, full tank checkbox :1964, station
  `AddressBookAutocomplete` :2180, last-fill grade prefill :635-691.
- Hosted by `frontend/src/components/tabs/FuelTab.tsx` (list + form modal) and list
  `frontend/src/components/FuelRecordList.tsx`.
- 19 form test files `frontend/src/components/__tests__/FuelRecordForm.*.test.tsx`.
- Recommended UI placement: new `frontend/src/components/fuel/FuelComponentsEditor.tsx`
  (rows replacing the single volume/price pair when "Blend" is toggled, default off) inside
  the form at the `liters` grid (:1836), and new `frontend/src/components/fuel/BlendCalculator.tsx`
  opened from a button in `FuelTab.tsx` (standalone use at the pump) and from the form
  (fills the component rows). Station readings: a panel on `frontend/src/pages/AddressBook.tsx`
  for gas stations plus a hint next to the station field, mirroring `FuelPriceHint`.
- Shared UI primitives `frontend/src/components/ui/` (Button, Field, NumberInput, Dialog,
  Drawer, ...); CONTRIBUTING requires using them and theme tokens.

## 9. Unit conversion layer

- Backend storage is metric-canonical; convert only at boundaries. `backend/app/utils/unit_adapters.py`
  (adapters per `UnitSet` token), `backend/app/constants/units.py:41 UnitSet` (volume token
  plus `secondary_gallon` US/imperial flavour). Adding a UnitSet field needs a migration of
  stored `default_unit_prefs` (:55-60): do not add one; volume and percent suffice.
- Frontend `frontend/src/utils/units.ts` (`UnitConverter` :62, `UnitFormatter` :237),
  `frontend/src/utils/unitAdapters.ts` (`adapterFor(units,'volume')` :227 with
  toCanonical/toDisplay), hooks `useUnitPreference`, `useUnitFormat`.
- CI unit gates: `frontend/scripts/validate-units.ts`, digest-pinned
  `frontend/scripts/units.manifest.json` + `.github/workflows/units-manifest-gate.yml`.
  Editing FuelRecordForm or adding a module with volume math requires re-dispositioning it
  in the manifest (expect this gate to fail first time).

## 10. i18n

- Frontend only (backend has no locale catalogs; API errors are English strings).
- English canonical, bundled: `frontend/src/locales/en/{analytics,common,forms,nav,settings,vehicles}.json`
  via `frontend/src/locales/enResources.ts`. Other locales lazy-loaded over HTTP from
  `frontend/public/locales/{de,fr,it,ms,pl,pt-BR,ru,uk}/` (`frontend/src/i18n.ts:27-47`).
  `fallbackLng: 'en'` (:34), `defaultNS: 'common'`. Fuel form keys live under `forms.json`
  `fuel.*` (e.g. `t('fuel.volume')`).
- `bun run validate:translations` (package.json :16) fails on broken placeholders, hardcoded
  UI strings (`validate-hardcoded-strings.ts`) and unused/unknown keys; missing keys in other
  locales only warn (TRANSLATING.md :99). So English-only new keys are acceptable.

## 11. Migrations (not Alembic)

- Custom runner `backend/app/migrations/runner.py`; numbered files `NNN_name.py`, 001-171 on
  main (next: `172_`). Auto-run at startup by `init_db()`. Docs:
  `backend/app/migrations/README.md`, auto-generated `INDEX.md` (`backend/tools/gen_migration_index.py`).
- Rules (README :7, :32-75): portable SQLite AND PostgreSQL, `inspect(engine)` only (no
  PRAGMA/sqlite_master), dialect-aware DDL (SERIAL vs INTEGER PRIMARY KEY AUTOINCREMENT,
  TIMESTAMP vs DATETIME), idempotent, `FATAL = True` when the model maps the column.
  `upgrade(engine=None)` or atomic `upgrade(conn)`.
- Downgrade: the runner never calls `downgrade()`. Upstream migrations are forward-only:
  ~46 of 1xx raise `NotImplementedError` (e.g. `158_line_item_recall_warranty.py:130`), the
  rest print "not supported" (e.g. `144_add_fuel_grade.py:59`). A real, tested
  `downgrade(engine)` would be new to the codebase; it is a fork-side guarantee (our C05),
  invoked only by our test. Dropping new tables is trivial; dropping added columns needs
  `ALTER TABLE ... DROP COLUMN` (SQLite >= 3.35, fine on Python 3.15's sqlite) and
  removing any index on them first.
- Tests: `backend/tests/migrations/test_NNN_*.py`, fixture `engine_for_migration`
  (`backend/tests/migrations/conftest.py:79`) parameterised sqlite + pg; PG leg skips unless
  `TEST_DATABASE_URL` is PostgreSQL. Template to copy: `test_144_add_fuel_grade.py`,
  `test_158_line_item_recall_warranty.py` (FK behaviour checked by deleting the target).
- Child-table precedent: `service_visits` -> `service_line_items`
  (`backend/app/models/service_visit.py:65-68` cascade="all, delete-orphan",
  `backend/app/models/service_line_item.py:38-41`, index :107).

## 12. Tests, CI, lint, types

- Backend layout `backend/tests/`: `integration/routes/` (API tests, most fuel tests, e.g.
  `test_fuel.py`, `test_fuel_octane_grade.py`, `test_export*.py`, `test_import*.py`,
  `test_widget*.py`), `migrations/`, `unit/` (incl. `unit/services/`), `services/`,
  `routes/`, `tasks/`, `utils/`, plus a few top-level files. `pytest.ini`: asyncio auto,
  session loop scope, `--strict-markers`.
- CI `.github/workflows/ci.yml` delegates to `homelabforge/shared-workflows python-react-ci.yml@v1.7.3`
  with Python 3.15, translations, PG migrations (5 shards), 2 backend / 3 frontend / 3 e2e
  shards. The PG job runs an explicit path list (ci.yml :44-66). `tests/unit/test_pg_ci_path.py`
  fails if a new top-level test file is not listed: put new tests in existing dirs
  (`tests/integration/routes/`, `tests/migrations/`, `tests/unit/services/`) so ci.yml need
  not change.
- PG locally: `docker-compose.test.yml` (postgres:16 sidecar, TZ Asia/Kolkata):
  `MYGARAGE_TEST_UID=$(id -u) MYGARAGE_TEST_GID=$(id -g) docker compose -f docker-compose.test.yml -p mygarage-test run --rm mygarage-test pytest tests/migrations/ -v`.
- All gates locally: `bin/ci-check` (needs docker, bun per `.bun-version`, node per `.nvmrc`).
- Backend lint/types: ruff format + ruff check, pyright strict (`backend/pyproject.toml:62-200`,
  enforced by `tests/unit/test_pyright_config.py`). requires-python >= 3.15.
- Frontend: `bun run lint` (eslint, max-warnings 0), `bun run type-check`, `bun run test:run`
  (vitest), `bun run validate:translations`, Playwright e2e in `frontend/e2e/`.
- API contract: after schema/route changes run `cd frontend && bun run generate:api` and
  commit `src/types/openapi.json` + `src/types/api.generated.ts` (CI "API Types Freshness").

## 13. Existing ethanol / flex-fuel concepts

- `FuelTypeEnum.E85` (constants/fuel.py:54) and `FuelGradeEnum.E85` (:74); NHTSA string
  normalisation maps "flex fuel"/"ethanol" to e85 (:196-202, :262, :371-376); vehicle
  `fuel_type_secondary` carries flex capability (vehicle.py:118); VIN fuel code "K" = flex
  (`backend/app/services/autoref.py:88`). Frontend label `e85: 'E85 / Flex Fuel'`
  (`frontend/src/constants/fuel.ts:56`).
- No ethanol percentage anywhere: grades are labels (E10 = "up to 10%"), not measurements.
  Nothing to migrate or reconcile.

## 14. CONTRIBUTING.md rules that affect the PR

- Conventional commits (`feat:`, `fix:`, `test:` ...); branch `feat/short-description`.
- CI must pass: tests, lint, type checks, PG migrations, CodeQL.
- `cd backend && ruff format . && ruff check . && pytest`; type hints on all functions,
  async DB work.
- Frontend: ESLint flat config, 2-space, functional components with explicit return types,
  use `src/components/ui/` primitives and semantic theme tokens, no new colours/tokens.
- Regenerate OpenAPI + TS types when routes/schemas change.
- "Open a GitHub Discussion to propose a feature before building it." Not yet done.

## 15. Recommended data model

Recommendation: child table for components, parent columns stay the totals.

- `fuel_record_components` (new, migration 172): id; `fuel_record_id` FK fuel_records
  ON DELETE CASCADE, indexed; `position` int; `liters` Numeric(9,3) > 0; `price_per_unit`
  Numeric(13,4) per litre, nullable; `cost` Numeric(12,2) nullable (gross);
  `fuel_grade` String(10) FuelGradeEnum nullable; `ethanol_pct` Numeric(5,2) 0-100;
  `ethanol_source` String(10) tester|label|assumed. ORM relationship on FuelRecord
  `components` ordered by position, cascade="all, delete-orphan", lazy="selectin".
- Parent `fuel_records` rules when components are present (computed by the service, never
  typed by the user): `liters = sum(c.liters)`, `cost = sum(c.cost) - rebate`,
  `price_per_unit = sum(c.cost)/sum(c.liters)` (4 dp), `price_basis='per_volume'`,
  `fuel_grade = NULL`. Single-fuel fill-ups have zero component rows and are untouched.
- `vehicles.fuel_tank_capacity_liters` Numeric(6,2) nullable (new column), editable on the
  vehicle form; calculator can override per use.
- `fuel_records.tank_level_before_pct` Numeric(5,2) nullable (new column; gauge before
  filling, used only for partial fills in tank tracking).
- Tank ethanol % is computed on read by a pure function over the vehicle's fill sequence
  (same style as `economy_periods`), not stored, so edits/deletes of old fills need no
  cascade recompute.
- Station readings: `station_ethanol_readings` (new): id; `address_book_id` FK address_book
  ON DELETE CASCADE; `fuel_grade` String(10) (FuelGradeEnum, E85/E10/...); `ethanol_pct`
  Numeric(5,2); `read_on` DATE; `source` String(10) tester|label|assumed; `notes` Text;
  `created_by_user_id` FK users ON DELETE SET NULL; `created_at`. Index
  (address_book_id, fuel_grade, read_on DESC). Hangs off AddressBook (household-global, like
  stations) not off fill-ups. Routes `/api/address-book/{id}/ethanol-readings` (GET newest
  first, POST, DELETE) next to `fuel_prices.py`.

Trade-offs:
- Child table (recommended): N components with no fixed cap, matches the service-line-items
  precedent, single-fuel rows and every volume consumer stay byte-identical, downgrade is a
  DROP TABLE. Costs: selectin load on fuel reads, JSON export/import must nest
  `components` (JSON_SCHEMA_VERSION 10 -> 11), CSV stays one row per fill (totals plus a
  derived blend % column).
- Columns on fuel_records (e.g. `liters_b`, `price_b`, `ethanol_pct_a/b`): no join, simpler
  CSV, but caps at 2 components, adds 5-6 mostly-NULL columns to the hottest table, every
  coverage test and both exporters change for all users, and downgrade needs DROP COLUMN x6.
- JSON blob column: cheapest migration, but untyped, not queryable for station/grade stats,
  against the codebase's typed-column style.

## 16. Task C: running the backend tests locally (this Mac)

- Tools: python3.15 3.15.2 (Homebrew), uv 0.11.16, node 22.22.3, docker CLI 29.5.3; no bun.
  Docker daemon not running (`docker info`: no socket at ~/.docker/run/docker.sock), so the
  PG stack and `bin/ci-check` cannot run as is.
- `cd backend && uv sync --frozen --python 3.15 --extra dev`: OK, 11 s.
- `uv run --frozen pytest -q tests/migrations/test_144_add_fuel_grade.py`: exit 139
  (segfault, no output). Same for any test using `tests/conftest.py`. `PYTHONFAULTHANDLER=1 ... -s`
  shows the crash in `pymupdf/_mupdf.so PyInit__mupdf` (PyMuPDF native wheel vs Homebrew
  Python 3.15.2 on macOS arm64). `pytest --noconftest tests/test_units.py --co` works
  (22 collected), so pytest itself is fine.
- Verdict: backend suite does not run natively here. Use the docker path (start Docker
  Desktop, then the compose command in section 12, which also gives the PG leg) or run on
  CT236/a Linux host. Stopped at the time box.
