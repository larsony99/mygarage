# Fuel blending: contract (generator r1 + evaluator r1 edits)

Status: generator draft r1, reviewed and edited by evaluator r1 (see "Review r1" at the
end and eval-r1.md). Isaac answered the open decisions on 2026-12-20 (all RESOLVED, see
"Open decisions" and "Review r4") and approved the evaluator r4 sensor-confirmed tank %
proposal the same day ("Review r5"). IDs C01-C19 keep their meaning; C20-C24 were added by
the evaluator.

Notation: E% = ethanol percent by volume, 0-100. "pp" = percentage points. All volumes are
stored and sent over the API in litres; all prices per litre. "gal" means the user's gallon
flavour (US or imperial) via the existing volume adapter. New backend tests go in existing
dirs (`tests/integration/routes/`, `tests/migrations/`, `tests/unit/services/`) so ci.yml's
PG path list and `tests/unit/test_pg_ci_path.py` need no change. `pytest X` means
`cd backend && uv run pytest X` (SQLite) plus the docker-compose.test.yml stack for the PG
leg (command in map.md section 12). Line numbers in map.md drift; tests name functions, not
lines.

## Data model

- C01 A fill-up stores 0..10 components in new table `fuel_record_components` (position,
  liters > 0 with 3 dp, price_per_unit per litre 4 dp nullable, cost 2 dp nullable (gross,
  before rebate), pump_label (C20) nullable, ethanol_pct 0-100 with 2 dp nullable,
  ethanol_source in tester|label|assumed, required when ethanol_pct is set). A list of
  exactly 1 component is allowed (it records a measured E% for an ordinary fill).
  The API accepts/returns `components: [...]` on create, update, get and list (list items
  carry them too). 422 for: pct outside 0-100, liters <= 0, more than 10 components,
  unknown source or pump_label, ethanol_source without ethanol_pct, ethanol_pct without
  ethanol_source (r2), components on a
  missed_fillup, components together with kwh or propane amounts, and a mix of priced and
  unpriced components (some with price_per_unit/cost, some with neither).
  Verify: `backend/tests/integration/routes/test_fuel_components.py` (create with 1, 2 and 3
  components, get, list, one test per 422 case above).
- C02 With components, the service computes and stores the parent totals; any parent
  `liters`, `cost` or `price_per_unit` the client sends in the same request is overwritten:
  - `cost_i` = the component's cost if sent, else `liters_i * price_i` rounded per C21.
  - `liters = sum(liters_i)` (exact, 3 dp).
  - If every component is priced: `cost = sum(cost_i) - (rebate or 0)`, 2 dp;
    `price_per_unit = sum(cost_i) / sum(liters_i)` rounded per C21 (the gross average pump
    price, same meaning as a single-fuel row where `cost` is net and `price_per_unit` is the
    pump price); `price_basis = 'per_volume'`. 422 if rebate > sum(cost_i).
  - If no component is priced: parent `cost`, `rebate` and `price_per_unit` are taken from
    the request as for a single-fuel fill (user knows only the total paid).
  - `fuel_grade` = the shared EN 16942 grade when every component has the same pump_label
    and that label maps to a FuelGradeEnum value (C20), else NULL. `fuel_type_used`,
    octane and every other parent field are stored as sent.
  - (r3) The label grade is stored only when `fuel_type_used` is unset or a petrol-family
    type (gasoline, hybrid, plugin_hybrid, e85); any other type (diesel, propane_lpg, cng,
    hydrogen, electric, other) gets `fuel_grade` NULL, on create, edit and import. The
    stored `fuel_type_used` is compared in canonical form (`normalize_fuel_type`), so a
    legacy `Gasoline` row counts as gasoline. v1 does not consult the vehicle's
    `fuel_type`: a blend on a diesel vehicle with `fuel_type_used` unset keeps the label
    grade (accepted gap; C18 stops it in the UI).
  - Computed parent values obey the typed parent's bounds (liters <= 9999.999, cost <=
    MONEY_MAX, price_per_unit <= UNIT_PRICE_MAX); past them the request is a 422 on SQLite
    and PostgreSQL alike (r2).
  Verify: test_fuel_components.py asserts each parent field on a hand-computed E85+E10 case:
  priced without rebate, priced with rebate, unpriced with a typed total, rebate > gross
  (422), and a sent parent `liters` that differs from the sum (overwritten).
- C03 Blend E% of a fill-up = sum(liters_i * pct_i) / sum(liters_i), rounded per C21,
  exposed as `blend_ethanol_pct` on FuelRecordResponse; NULL when the fill has no components
  or any component's ethanol_pct is NULL. Verify: pure-function cases in
  `backend/tests/unit/services/test_fuel_blend.py` + the response field in
  test_fuel_components.py.
- C04 Single-fuel unchanged. A fill-up created, read, edited, exported or imported without
  `components` produces the same DB row and the same API/CSV/JSON values as upstream; the
  only differences are additive response keys (`components: []`, `blend_ethanol_pct: null`,
  `tank_ethanol_pct`, `tank_ethanol_computed_pct`, `tank_ethanol_confirmed_pct: null`,
  `tank_level_before_pct: null`), the version bumps in C13 and the new
  CSV columns in C13. The migration modifies no existing row. Verify: (a) whole existing
  suite green; edits to existing tests are limited to (i) the export coverage/version/
  corpus tests named in C13, (ii) CSV/JSON version literals and fuel CSV header lists that
  move with C13's bumps, and (iii) registries that must list a new column or field
  (test_136 ADDED_AFTER_136, _money_names MONEY_COLUMNS, test_money_input_bounds CASES,
  test_update_null_contract, test_export_column_classification); no assertion is removed
  or loosened, and the eval round lists every edited file (r2);
  (b) `test_fuel_components.py::test_single_fuel_payload_unchanged` compares a single-fuel
  create/get with a frozen expected dict; (c) C05's test checks a pre-seeded fuel row and
  vehicle row are identical after upgrade.
- C05 Migration `172_add_fuel_blending.py` (or the next free number at build time, C23)
  creates `fuel_record_components` and `station_ethanol_readings`, adds nullable
  `vehicles.fuel_tank_capacity_liters`, nullable `fuel_records.tank_level_before_pct`
  and (r5, C10) nullable `fuel_records.tank_ethanol_confirmed_pct` Numeric(5,2) 0-100
  (folded into the same unreleased migration),
  with no server defaults and no change to existing columns, indexes or rows. FATAL = True
  (the ORM maps the new columns, so every fuel query fails without them). Idempotent (second
  run is a no-op). Follows the README rules (inspect(), dialect-aware DDL). `downgrade()`
  follows the upstream convention (forward-only, raises NotImplementedError); the runner
  never calls it. Rollback guarantee instead: the change is additive-only, so (1) the
  pre-feature image (upstream v3.12.1) runs unmodified on a migrated database, and (2) the
  documented rollback is "restore the pre-upgrade backup" (the existing full backup).
  Verify: `backend/tests/migrations/test_172_add_fuel_blending.py` with
  `engine_for_migration` (both legs): build the pre-172 schema WITHOUT the new
  tables/columns (not `create_all` of the new models, which would make the migration a
  no-op; copy the test_158 pattern), seed a vehicle, fill-up and address-book entry,
  upgrade, idempotent rerun, assert every pre-172 table/column/index is unchanged in type
  and nullability and the seeded rows are byte-identical, FK cascade by deleting the parent
  fill-up and the address-book entry, and a create_all-vs-migration structural match for
  the new objects (test_158 `test_create_all_matches_the_migration` pattern). The PG leg
  must run, not skip: paste the docker-compose.test.yml output into the eval round. Manual
  (C19): boot the v3.12.1 image on a copy of the migrated CT236 DB, list, create and delete
  a fill-up that has components.
- C17 ORM: `FuelRecord.components` ordered by position, cascade delete-orphan, eager
  (selectin) so async responses never lazy-load. Update semantics:
  - update without the `components` key leaves components untouched;
  - update with a non-empty list replaces the whole set and recomputes the parent (C02);
  - update with `components: []` deletes the rows and leaves the parent totals as they
    were, after which the fill is an ordinary single-fuel fill (its totals editable again);
  - update that changes only `rebate` on a priced blended fill recomputes `cost`;
  - deleting the fill-up (or the vehicle) deletes its components.
  Derived values (blend %, tank %) are computed on read, so no other row is rewritten by
  an edit or delete. Verify: test_fuel_components.py (omit, replace, empty list, rebate-only
  edit, delete, vehicle delete, and an edit of an older fill's component E% changing a
  later fill's `tank_ethanol_pct` on the next GET).

## Calculator

- C06 (r4: v1 is fill-to-full only, Open decision 1; no fixed-gallon or fixed-dollar
  split) Pure function `plan_fill_to_full(cap_l, current_l, current_pct, pump_a_pct,
  pump_b_pct, target_pct)` in `backend/app/services/fuel_blend.py`, Decimal in and out:
  Fill = cap - current, A = (cap*T - current*current_pct - Fill*B%) / (A% - B%),
  B = Fill - A. Exposed via `POST /api/vehicles/{vin}/fuel/blend-plan` with body
  `{target_pct, current_level_pct (gauge 0-100) or current_l, current_pct?, cap_l?,
  station_id?, pump_a_label?, pump_b_label?, pump_a_pct?, pump_b_pct?}`: cap defaults to the
  vehicle's `fuel_tank_capacity_liters`, current % to the newest C09 tank %, pump %s to the
  C12 newest readings for (station, label). 422 when a required input is still missing
  after defaults (named in the error), or any % is outside 0-100, or cap <= 0, or
  current > cap. Response: `{reachable, fill_l, pump_a_l, pump_b_l, result_pct,
  closest_pct, inputs_used}` where `inputs_used` echoes every defaulted value and, for
  defaulted pump %s, the reading id and read_on date. (r4) `result_pct` is the % the
  returned volumes give; `closest_pct` always equals it (C07's "closest" in the
  unreachable branches, the same number when reachable, never null). (r5) The current-%
  default is the newest liquid fill's effective tank % (C10): its
  `tank_ethanol_confirmed_pct` when set (`inputs_used.current_pct.source = "sensor"`,
  with `fuel_record_id`), else its computed value (`"tank_history"`). When neither exists
  the route 422s naming `current_pct` unless the user types it.
  Volumes and percents rounded per C21;
  `pump_a_l + pump_b_l == fill_l` exactly after rounding. Verify: >= 12 table-driven cases
  in test_fuel_blend.py with hand-written expected litres, matched within 0.001 L and
  0.01 pp: empty, half and near-full tank, target equal to current %, pumps passed in either
  order (A% < B%), a target exactly at all-A and at all-B. Route tests in
  test_fuel_components.py: defaults from vehicle capacity, tank % and station reading;
  each 422.
- C07 Unreachable and edge cases, never a negative volume:
  - Fill <= 0 (full or over-full): reachable iff |target - current_pct| <= 0.01 pp;
    volumes 0; closest_pct = current_pct.
  - A% == B%: the result % is fixed; reachable iff it is within 0.01 pp of target; volumes
    all on pump A.
  - A < 0 or A > Fill (before rounding): volumes are all-B (A < 0) or all-A (A > Fill);
    closest_pct = the % those volumes give.
  - (r5, F10/F11) In every branch `reachable` is decided the same way, from the rounded
    result: reachable iff |result_pct - target_pct| <= 0.01 pp, where result_pct is the
    0.01-rounded % the returned (0.001 L) volumes give. So an unreachable-branch
    endpoint within 0.01 pp of the target is reachable (F10), and a tiny tank whose
    rounded volumes miss the target by more is not (F11).
  Verify: test_fuel_blend.py (target above both pumps, below both pumps, equal pumps
  reachable and unreachable, already-full tank, over-full input).
- C08 Units: request and response carry litres; the UI converts with the existing volume
  adapter (`adapterFor(units,'volume')`) and the tank level as a gauge percent, honouring US
  vs imperial gallons. Verify: `frontend/src/components/__tests__/BlendCalculator.test.tsx`
  renders for a US-gal, an imperial-gal and an L user; all three send the same canonical
  request for equivalent input (e.g. 15.000 US gal = 56.781 L entered as tank size) and
  display the same response converted (56.781 L shows as 15.000 gal US / 12.490 gal UK,
  within the formatter's display precision); new modules have rows in
  `frontend/scripts/units.manifest.json`; `bun run validate:units` and the units-manifest
  gate pass.

## Tank tracking

- C09 Tank E% after each fill is computed on read by a pure function over the vehicle's
  liquid fills ordered by (date, filled_at time or start of day, odometer, id); it does
  NOT reuse `economy_sequence`, which drops readingless fills before the first or after the
  last full tank and would silently skip fuel. Per fill, with cap = vehicle capacity:
  - full fill (`is_full_tank`): remaining = max(0, cap - fill_liters); after = cap;
  - partial fill with `tank_level_before_pct`: remaining = level/100 * cap;
    after = min(cap, remaining + fill_liters);
  - added E% = the C03 blend % of the E%s the user entered on the fill's components
    (r4, Open decision 2: what the user enters, a label default such as E10 = 10 typed or
    prefilled in the UI counts as entered; `ethanol_source` is recorded but never changes
    the math, and the app never infers an E% from a label, grade or station);
  - new% = (remaining*prev% + fill_liters*added%) / (remaining + fill_liters), rounded per
    C21 only at output (the chain carries full Decimal precision);
  - when remaining == 0, prev% is not needed.
  Recomputed on every read, so an edit to any earlier fill (its components' E%, litres,
  gauge, full flag, date) moves every later fill's value on the next GET (C17).
  Liquid fills are records with `liters` > 0 or `missed_fillup`; kWh-only and
  propane-only records are skipped and get `tank_ethanol_pct` null. (r5, F12) A
  `missed_fillup` with no amounts (no litres, kWh or propane) is a liquid fill only when
  its fuel type indicates the liquid tank: a `tank_ethanol_confirmed_pct` on it, or a
  canonical `fuel_type_used` of gasoline, hybrid, plugin_hybrid, e85 or diesel, or (when
  `fuel_type_used` is unset) a vehicle that has no second non-liquid fuel (vehicle
  `fuel_type` not plugin_hybrid/electric/propane_lpg/cng/hydrogen and
  `fuel_type_secondary` not electric/propane_lpg/cng/hydrogen). Otherwise (a skipped
  charge or LPG fill on a PHEV or bi-fuel vehicle, or a non-liquid `fuel_type_used`) it
  is skipped like a kWh/propane record and does not null the petrol chain.
  Exposed as `tank_ethanol_pct` on FuelRecordResponse (get and list). Verify: 3-to-5-fill
  hand-computed sequences in test_fuel_blend.py within 0.01 pp, including a fill larger
  than capacity, a partial with a gauge reading, a readingless fill after the last full
  tank, and two fills on the same date ordered by time.
- C10 (r5, owner's sensor model, owner-approved 2026-12-20; replaces the r4 restart rule)
  An entered E% is used as is, whatever its source. A fill may carry
  `tank_ethanol_confirmed_pct`: the tank's ethanol % the car's flex-fuel sensor showed
  after that fill. It is optional, allowed on any liquid fill including a `missed_fillup`
  (422 on a kWh or propane record), 0-100 with 2 dp (422 outside or finer), and changes
  no component or parent total. Per fill, in C09 order: if confirmed is set, the fill's
  tank % is the confirmed value; otherwise it is the C09 computed value. The value carried
  to the next fill is that effective value. The computed value is NULL when:
  - the vehicle has no `fuel_tank_capacity_liters` (every computed value NULL; a
    confirmed value is still that fill's effective value);
  - the fill is a `missed_fillup` (fuel of unknown amount and E% went in);
  - the fill has no entered E% (no components, or a component without `ethanol_pct`);
  - a partial fill has no `tank_level_before_pct` (the fuel already in is unknown);
  - fuel was left in the tank (remaining > 0) and the previous fill has no effective
    value (including the first liquid fill).
  A fill with nothing left in the tank (remaining == 0 exactly: a full fill whose litres
  reach capacity, or a gauge reading of 0) starts the chain at its own blend %. The app
  never assumes the leftover fuel's E%: after a NULL the chain stays NULL until a
  confirmed value or a remaining == 0 fill. FuelRecordResponse carries `tank_ethanol_pct`
  (effective), `tank_ethanol_computed_pct` (the C09 value, null as above, shown so the
  owner can see drift) and `tank_ethanol_confirmed_pct` (stored). Editing or clearing a
  confirmed value, or any earlier fill, moves every later value on the next read. The
  calculator's typed current % (C06) is not persisted.
  Verify: test_fuel_blend.py and test_fuel_components.py: first fill with leftover fuel ->
  NULL; NULL then an unconfirmed fill -> NULL; NULL then a confirmed fill -> the confirmed
  value, and the next fill computes from it; a confirmed value overriding a computed one;
  confirmed on a missed fill seeds the next; remaining == 0 restarts; clearing the
  confirmed value reverts; 422 outside 0-100 or > 2 dp; read-share cannot set it.

## Station ethanol log

- C11 Table `station_ethanol_readings`, per AddressBook entry and pump_label (C20), with
  read_on date, ethanol_pct (0-100, 2 dp), source (tester|label|assumed), notes,
  created_by_user_id (NULL when auth is off), created_at (written by the app in UTC, no
  server default: test_134 forbids new func.now() defaults; r2). Routes under
  `/api/address-book/{id}/ethanol-readings`: GET (newest first by read_on, then id; optional
  `?pump_label=`), POST, DELETE `/{reading_id}`. Access is the same as the address book
  itself: any signed-in user (or anyone when auth mode is none) may read, add and delete,
  so no new permission model. 404 for a missing entry or a reading that belongs to another
  entry; 422 if the entry is not a gas station (`utils/gas_station.is_gas_station`) or a
  field is invalid. Deleting the station deletes its readings. Verify:
  `backend/tests/integration/routes/test_station_ethanol_readings.py` (CRUD, ordering incl.
  same-day tie, 404 cross-entry delete, 422 non-station, cascade, auth-off created_by NULL,
  unauthenticated 401 when auth is on).
- C12 The calculator's pump A/B % and the components editor's E% and source pre-fill from
  the newest reading for (station, pump_label) and show its date; the user can overwrite.
  No reading -> field left empty (for the editor) or 422 from the route (C06) unless the
  user types it. Verify: `frontend/src/components/__tests__/FuelComponentsEditor.test.tsx`
  (mocked readings: prefill, overwrite kept, no reading) and the blend-plan default in
  test_fuel_components.py.

## Compatibility and quality

- C13 Existing surfaces keep working. Full backup/restore (DB snapshot) carries the new
  tables. Vehicle JSON export nests `components` per fuel record (every component column)
  and the vehicle section carries `fuel_tank_capacity_liters`; JSON_SCHEMA_VERSION
  10 -> 11. JSON numbers follow the existing `_json_value` convention (floats), and a round
  trip must still restore every stored component and parent value exactly (r2). Anything
  the API accepts must import back from its own export (r2). Import of a v11 file
  recreates components and recomputes the parent through
  the C02 code path, ending with the same parent values as exported; a v10 file imports as
  before. (r5) Each fuel record in the v11 JSON also carries
  `tank_ethanol_confirmed_pct` and imports back. Station readings are not in the vehicle
  JSON (only in the full backup). CSV
  keeps one row per fill with totals plus `blend_ethanol_pct`, `tank_level_before_pct`
  and (r5) `tank_ethanol_confirmed_pct` columns (headers `Blend Ethanol (%)`, `Tank
  Level Before (%)`, `Tank Ethanol Confirmed (%)`; the last imports back);
  CSV_SCHEMA_VERSION 9 -> 10 (this changes the `units_version` cell of every CSV
  export, which is the codebase's convention); a v10 fuel CSV imports as single-fuel rows
  with the totals (components are not carried by CSV, said in the import docs/help).
  Fuelio, Drivvo, Tesla, Telegram `/fuel` and the webhook still create single-fuel rows.
  StationFuelStats and the homepage widget keep their shape.
  Verify: add a FuelRecordComponent spec and the vehicle column to
  `tests/integration/routes/test_export_json_coverage.py`; update
  `test_export_schema_coverage.py` and `test_export_schema_version.py` literals; add the
  v10 fuel CSV header shape to `test_import_compatibility_corpus.py`; add
  `tests/integration/routes/test_import_json_fuel_components.py` (v10 import, v11 round
  trip comparing parent and components field by field); these pass unedited:
  `test_import_third_party.py`, `tests/unit/services/test_telegram_fuel_commands.py`,
  `test_widget*.py`, `test_address_book_fuel_stats.py`,
  `tests/unit/test_restore_at_startup.py`.
- C14 Economy/MPG: a blended fill's L/100km equals the same fill logged single-fuel with
  the same total litres (economy_periods untouched). Verify: test_fuel_components.py
  compares `l_per_100km` for both on a fixed 3-fill sequence; `git diff upstream/main --
  backend/app/services/fuel_service.py` shows no change inside `economy_periods` or
  `economy_sequence`.
- C15 i18n: every new UI string is a key in `frontend/src/locales/en/` (fuel strings in
  `forms.json`); other locales fall back to English; `bun run validate:translations`
  passes with no additions to `scripts/hardcoded-strings.baseline.json`. Verify: command
  output in the eval round.
- C16 Gates: `ruff format --check . && ruff check .`, pyright strict, full backend pytest
  (SQLite and PG), the security tripwire (`.github/scripts/security-tripwire.sh`, i.e.
  `backend/tools/authz_tripwire.py`), `bun run lint && bun run type-check && bun run
  test:run`, `bun run generate:api` leaves the committed `frontend/src/types/openapi.json`
  and `api.generated.ts` unchanged (regenerated in the same commit as each schema/route
  change), units-manifest gate, Playwright e2e. Verify: `bin/ci-check --all` on a docker
  host, or a green fork CI run on feat/fuel-blending (link in the eval round).
- C18 UI uses `src/components/ui/` primitives and theme tokens only. The blend editor is
  off by default, so the single-fuel form looks, tabs and auto-totals exactly as today;
  with the editor on, the parent volume/price/cost boxes are read-only and show the
  server's C02 values (the form's existing auto-total does not run on them). (r3) The
  pump-label picker is offered only when the fill's fuel type (or, if unset, the vehicle's
  `fuel_type`/`fuel_type_secondary`) is petrol-family per C02. (r5) The fill form gets one
  optional "Sensor reading after fill (E%)" field (`tank_ethanol_confirmed_pct`). Verify:
  existing `FuelRecordForm.*.test.tsx` pass unedited, FuelComponentsEditor.test.tsx covers
  the read-only totals, plus a manual screenshot of the default form on CT236.
- C19 Manual end to end on CT236: log an E85 + E10 fill, see blend % and tank %, add a
  station reading, open the calculator and get a split, export JSON, re-import into a
  scratch vehicle, and the C05 old-image boot check. Verify: manual step, screenshots
  referenced in log.md.
- C20 Pump labels. Components and station readings use a new vocabulary
  `ETHANOL_PUMP_LABELS` in `backend/app/constants/fuel.py`: E0, E5, E10, E15, E85, OTHER
  (US pumps sell E0, E15 and flex "E85" that is often 51-83 %; FuelGradeEnum has only the
  EN 16942 labels E5/E10/E85 and is left unchanged). Mapping to the parent `fuel_grade`
  (C02): E5->E5, E10->E10, E85->E85, others -> NULL. The label is a name, not a
  measurement: E% always comes from `ethanol_pct`. Verify: test_fuel_components.py (each
  label accepted, unknown 422, the mapping); FuelGradeEnum tests pass unedited.
- C21 Precision. All backend math in Decimal (no float). Storage rounding is the column's
  ScaledNumeric ROUND_HALF_UP; computed values are quantized with ROUND_HALF_UP before
  being stored or returned: litres 0.001, money 0.01, price per litre 0.0001, percents
  0.01. In the calculator B is computed as fill_l - rounded A, so the parts sum exactly.
  Verify: test_fuel_blend.py rounding cases (a .0005 L half-up case; 3 components whose
  costs sum to a value needing rounding) and a test that `fuel_blend.py` imports no float
  math (`math`, `float(`) beyond parsing.
- C22 Permissions. Component writes ride on the fill-up's existing gate (create/update/
  delete require `get_vehicle_or_403(..., require_write=True)`); a read-shared user sees
  components but cannot change them. `POST .../blend-plan` writes nothing and needs read
  access only: it calls `get_vehicle_or_403` without require_write and carries the
  `# tripwire: read-only` pragma so the tripwire passes. Verify:
  test_fuel_components.py (read-share user: GET 200 with components, PUT components 403,
  blend-plan 200; non-shared user 403/404 as the existing fuel routes do) and the tripwire
  in C16.
- C23 Migration hygiene. `backend/app/migrations/INDEX.md` is regenerated with
  `python tools/gen_migration_index.py` (`tests/migrations/test_migration_index.py`
  passes); `tests/migrations/test_schema_parity.py` passes (model and migration agree).
  Before the build starts and at every rebase, the migration takes the next free number on
  upstream/main; because the runner tracks applied migrations by file stem and C05 is
  idempotent, a renumber only re-runs a no-op on CT236 (note it in log.md). Verify: the
  two tests above; `ls backend/app/migrations` on the rebased branch shows no duplicate
  number.
- C24 Vehicle tank capacity. `fuel_tank_capacity_liters` (Numeric(6,2), > 0 and <= 2000,
  nullable) is on vehicle create/update/response schemas and the vehicle form (entered in
  the user's volume unit through the adapter), and in the vehicle JSON export (C13).
  Verify: a vehicle route test (set, clear, 422 on 0 and negative; the API is litres only,
  so "gal input converts" is verified in the vehicle-form frontend test, r2) in
  `tests/integration/routes/test_fuel_components.py`, and a units-manifest row for any
  touched vehicle form module.

## Open decisions (RESOLVED by Isaac, 2026-12-20)

1. RESOLVED 2026-12-20: calculator v1 is fill-to-full only. The partial, fixed-gallon and
   fixed-dollar split is out of v1 and parked in plan.md's backlog. Affects C06.
2. RESOLVED 2026-12-20: each component's ethanol % is simply what the user enters (a label
   default such as E10 = 10, or the user's own E85 value, is allowed). The app does not
   infer, estimate or mark unmeasured fills unknown; the owner confirms the real content
   with the car's flex-fuel sensor and edits the fill if it is wrong. Tank % (C09) is
   computed from the entered values carried forward fill to fill and recomputed when any
   earlier fill is edited. The "unknown until measured" state machine is dropped from
   C10; NULL only where the value truly can't be computed (missed_fillup, no tank
   capacity, and the two missing-input cases listed in C10). `ethanol_source` is still
   recorded but has no effect on the math. Affects C06 (current-% default), C09, C10.
3. RESOLVED 2026-12-20: the upstream GitHub Discussion has been posted by the owner.
   Nothing to do.

## Review r1 (evaluator, 2026-12-20)

Changes made to this file and why (details and citations in eval-r1.md):

- Header: state the 0..10 cap, pp notation, "tests name functions, not lines".
- C01: cap at 10 components; 1 component allowed; pump_label replaces fuel_grade (C20);
  ethanol_pct nullable with source required when set; list endpoint carries components;
  named 422 cases (missed fill, kwh/propane, mixed priced/unpriced). Was untestable on
  what "unknown grade" meant and silent on 1 component.
- C02: defined per-component cost from price, rebate application, rebate > gross (422),
  the unpriced case, what parent price_per_unit means (gross weighted average pump price,
  matching models/fuel.py where cost is net), and parent fuel_grade only when uniform.
  The draft always cleared fuel_grade and assumed every component is priced.
- C03: NULL when any component E% is unknown; rounding via C21.
- C04: names the corpus test and the vehicle row.
- C05: dropped the fork-only real downgrade. Upstream migrations are forward-only and the
  runner never calls downgrade(); a downgrade nobody runs is dead code in the upstream PR
  and after it schema_migrations still stamps 172. Replaced with an additive-only rule
  plus two real rollback guarantees (old image runs on migrated DB; restore backup), and
  the pre-state test pattern, because running the migration after create_all of the new
  models makes it a no-op (tests/migrations/_baseline.py documents this exact bug).
- C06: Decimal; request body with gauge level, station and pump labels; 422 rules;
  `inputs_used` echo; tolerance tightened from 0.38 L (0.1 gal) to 0.001 L / 0.01 pp,
  since a deterministic function compared with hand math should match to rounding, and
  0.38 L is in US gallons only (0.1 imperial gal is 0.45 L).
- C07: equal pumps and full tank can be reachable; defined exact volumes for each branch.
- C08: US, imperial and litre users; explicit conversion example; manifest rows.
- C09: own ordering instead of economy_sequence (drops readingless fills before the
  first/after the last full tank, fuel_service.economy_sequence docstring); clamp remaining
  at 0 for fills larger than nominal capacity; carry precision, round at output.
- C10: missed_fillup defined as unknown fuel in; recovery tied to Open decision 2. The
  draft's "fill equals capacity" almost never happens with an unclamped remaining.
- C11: access stated as the address book's (any signed-in user; routes/address_book.py
  uses require_auth only), gas-station check, cross-entry 404, auth-off created_by.
- C12: no-reading behaviour; show reading date.
- C13: nested component spec in the JSON coverage test, vehicle capacity column, import
  recomputes via C02, CSV corpus shape, CSV version bump touches every CSV export.
- C14: also economy_sequence unchanged.
- C15: no hardcoded-strings baseline additions.
- C16: added the security tripwire gate (CI runs it; map omitted it).
- C18: parent totals read-only with the editor on; auto-total must not fight C02.
- C19: adds the old-image boot check.
- New C20 (pump labels: FuelGradeEnum has no E0/E15), C21 (precision), C22 (permissions,
  tripwire pragma for a POST that writes nothing), C23 (INDEX.md, schema parity, migration
  renumber at rebase), C24 (vehicle tank capacity field had no criterion).
- Open decisions: kept 3; #1 reworded; #2 now also asks how an unknown tank % recovers
  (the draft's "until a measured fill" contradicted C10); #3 given a default.

## Review r2 (evaluator, 2026-12-20, review of build r1)

Generator disputes from its build r1 log entry, ruled in eval-r2.md:

- C04 test-edit scope: ACCEPTED. Every edit in the 13 modified existing test files is a
  version literal, a header list or a new-column/field registration (checked hunk by
  hunk; none removes or loosens an assertion). C04(a) now names the allowed kinds of edit.
- created_at without a server default: ACCEPTED (test_134 rule); noted in C11.
- C24 "gal input converts" is a frontend check: ACCEPTED; moved to the vehicle form test.
- ethanol_pct without ethanol_source is a 422: ACCEPTED; it follows from C01's "required
  when ethanol_pct is set" and is now listed among C01's 422 cases.
- JSON numbers as floats: ACCEPTED with a condition added to C13 (exact round trip; eval-r2
  test_c13_precise_component_values_survive_json_floats passes on both databases).
- Added from findings F1/F2: C02 computed parent values obey the typed parent's bounds
  (422 on both databases); C13 "anything the API accepts must import back from its own
  export".

## Review r3 (evaluator, 2026-12-20, verification of fix r2)

- F1/F2 verified on both databases (eval-r3.md); no wording change to the C02 bounds bullet.
- C02: the generator's F5 grade rule written into the contract, plus the canonical
  comparison of the stored `fuel_type_used` (new MINOR F8: a legacy `Gasoline` row loses
  the grade on edit today).
- Ruling on the generator's noted gap: a diesel vehicle with `fuel_type_used` unset keeping
  the label grade is ACCEPTED for v1 (record-level field only; upstream doesn't enforce
  grade-vs-type for typed grades); C18 now hides the pump-label picker for non-petrol fuel
  types so the UI can't produce it.

## Review r4 (planner-of-record, 2026-12-20, owner decisions)

- Open decisions 1-3 marked RESOLVED with Isaac's answers.
- C06: fill-to-full only (decision 1); `closest_pct` == `result_pct` in every branch (fits C07); current-%
  default is the newest fill's tank %, 422 naming `current_pct` when that is null.
- C09: added E% is the entered component E% (decision 2), `ethanol_source` ignored by the
  math; recompute-on-read stated; which records are liquid fills.
- C10: rewritten. The evaluator r1 default (unknown until a fill that holds the whole
  tank) is replaced by the owner's rule. Planner ruling on the gap the decision leaves
  open: the two missing-input cases (no E% entered, partial without a gauge reading) are
  NULL because there is no number to carry, and the chain restarts at the next fill
  instead of staying NULL, which is what "carried forward fill to fill" needs. The
  evaluator may challenge the restart rule; the owner's sensor check is the backstop.

## Review r5 (planner-of-record, 2026-12-20, owner-approved evaluator r4 proposal)

Isaac approved eval-r4.md's "Proposed contract wording" on 2026-12-20. Applied:

- F9 MAJOR: RESOLVED by owner decision (sensor-confirmed model). Ruling (b) (restart at
  the fill's own % after a NULL or at the chain head) is withdrawn, no threshold
  replaces it. C10 rewritten with the evaluator's wording: optional per-fill
  `tank_ethanol_confirmed_pct` overrides that fill's tank % and seeds the next; the chain
  resumes only at a confirmed value or a remaining == 0 fill; responses carry effective,
  computed and confirmed values. Planner additions, testable: 422 on a kWh/propane record
  (a confirmed tank % only means something on a liquid fill), and with no tank capacity
  a confirmed value is still that fill's effective value (only the computed one is NULL).
- C05: the column is folded into the unreleased fork migration 172 (nothing is released;
  C23 renumbering applies at the upstream rebase, where 172/173 are now taken on
  upstream/main by 172_auth_sessions and 173_two_factor).
- C06: current-% default prefers the confirmed value (`source "sensor"`), then the
  computed one (`"tank_history"`), else 422 `current_pct`.
- C07 (F10, F11): `reachable` is |result_pct - target| <= 0.01 pp in every branch,
  computed from the rounded result.
- C09 (F12): a no-amount `missed_fillup` counts as a liquid fill only when its fuel type
  (record, else vehicle) indicates the liquid tank, or it carries a confirmed value.
- C13: the column rides in the v11 JSON and the v10 CSV and imports back. No further
  version bump: JSON 11 / CSV 10 were introduced by this same unreleased branch, so no
  released export has the v11/v10 shape without the column.
- C04: the additive response keys list the two new tank keys. Generator and evaluator
  tests that encoded the r4 restart rule or the r4 `reachable` asymmetry change with the
  contract (C04 allows it as a contract-driven edit); each one is listed in log.md.
- C18: one optional "Sensor reading after fill (E%)" field (frontend, later round).

