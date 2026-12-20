# Evaluator r1: map and contract review

Evaluator: separate agent from the generator. Read upstream/main @ 8b8bddf8 (v3.12.1) in a
fresh clone (`~/.hermes/cache/scratch/mg-eval1`, worktree `mg-eval1-code`). Plan-only
grading: executability of the contract, not passing tests. feat/fuel-blending not touched.

## 1. map.md verification

CONFIRMED = claim holds at 8b8bddf8 (small line drift of 1-2 lines counted as confirmed).
WRONG = claim false or materially off; correction cited.

| # | Claim (map section) | Result | Evidence / correction |
|---|---|---|---|
| 1 | FuelRecord in models/fuel.py, liters ScaledNumeric(9,3) :44, cost (12,2) :57 net of rebate :61, price_per_unit (13,4) :62, price_basis :64 (s1) | CONFIRMED | models/fuel.py:44,57-62,64; comment :58-60 "cost stores the NET (price x volume - rebate)" |
| 2 | fuel_type_used :67, octane :71, octane_scale :75, diesel_grade :76, fuel_grade :80, is_full_tank :81, missed_fillup :82, is_hauling :83, station FK SET NULL :94, freetext :97, vehicle relationship :115 (s1) | CONFIRMED | same file, exact lines |
| 3 | Vehicle fuel_records cascade at vehicle.py:214; def_tank_capacity_liters :173, oil :176; no fuel tank capacity (s1) | CONFIRMED | vehicle.py:173,176,214-216; no `fuel_tank` anywhere in models |
| 4 | Schemas line refs (_validate_fuel_type_enum :67, _validate_fuel_grade :131, check_reading_and_amount :221, Base :256, Create :439, validator :528, Update :591, Response :777, List :923, ReceiptDraft :984; 1014 lines) (s1) | CONFIRMED | schemas/fuel.py, exact |
| 5 | FuelTypeEnum :40 with E85, FuelGradeEnum :61, GRADES_FOR_FUEL_TYPE :101 (s1) | CONFIRMED | constants/fuel.py:40,54,61,101. Omission: FuelGradeEnum has no E0/E15 (US pump labels) -> contract C20 |
| 6 | economy_periods :390 is the single source of truth, sums record.liters between full-tank endpoints (s2) | CONFIRMED | fuel_service.py:390-449, docstring :391-406, `liters_since += record.liters` :419-420 |
| 7 | FuelRecordService :790, create :937, FuelRecord(**record_dict) ~:997, update :1100, delete :1334, build_fuel_response :88, _fuel_response :111 (s2) | CONFIRMED | fuel_service.py:790,937,999,1100,1334,88,111; pops at :962,:968 |
| 8 | fuel_ingest WebhookFuelPayload :66, liters :79, create_fuel_record :187 (s2); side effects :26 | CONFIRMED | fuel_ingest.py:66,79,187; fuel_side_effects.py:26 |
| 9 | AddressBookEntry household-global, no user_id; gas_station test; poi_metadata :60 (s3) | CONFIRMED | models/address_book.py (no user_id), :57,:60; utils/gas_station.py |
| 10 | resolve_fuel_station :24; StationFuelKind :124, StationFuelStats :136, fuel_stats :170; _station_fuel_stats :94 (s3) | CONFIRMED | exact lines |
| 11 | fuel_prices router :32, useFuelPrices.ts :27, FuelPriceHint (s3) | CONFIRMED | fuel_prices.py:32; useFuelPrices.ts hook defined :19, API call :27 |
| 12 | Economy consumers read liters only (analytics :57, dataframes :72/:140, dashboard :136, widget, report :480-490) (s4) | CONFIRMED | analytics_service/fuel.py:57; dataframes.py:72,140; dashboard.py:136; widget_aggregation.py:49,629; report_service.py:480-490 |
| 13 | Export versions CSV "9", JSON "10" at export.py:143-144 (s5) | CONFIRMED | export.py:143-144. Note: CSV_SCHEMA_VERSION is shared by every CSV export (hours, tax, notes...: test_export_schema_version.py:95-212), so a bump changes all of them |
| 14 | export_fuel_records_csv :667, export_vehicle_json :1452, fuel section :1754, `_json_columns` (:270) (s5) | WRONG (minor) | decorators at :667/:1452, defs at :669/:1454, fuel section :1756; `_json_columns` is defined at :244; :270 is `_FUEL_JSON_EXCLUDE` |
| 15 | Export guard tests json coverage / schema coverage / schema version (s5) | CONFIRMED | all three exist in tests/integration/routes/. Omission: `test_import_compatibility_corpus.py` enumerates every CSV header shape ever emitted, so a new fuel CSV shape must be added there -> C13 |
| 16 | Backup: SQLite snapshot :159, pg_dump :182; restore staged (s5) | CONFIRMED | backup_service.py:159 `_snapshot_sqlite`, :182 `_pg_dump` |
| 17 | Vehicle JSON import sections :175, fuel import :947-1030 (s5) | CONFIRMED | vehicle_json.py:176 `_JSON_IMPORT_SECTIONS`, `_import_fuel_records` :930, v2/v3 handling :950-960 |
| 18 | Importers fuel_csv.py / third_party.py / _fuel.py single-fuel (s6) | CONFIRMED | files exist, rows carry liters/price/cost |
| 19 | Telegram parse_fuel_command :82, build_payload :120, handle_message :184 (s7) | CONFIRMED | exact |
| 20 | FuelRecordForm.tsx 2388 lines; form :1695, liters :1838, FuelPriceHint :1874, full tank :1964, station :2180 (s8) | CONFIRMED | exact (AddressBookAutocomplete at :2181) |
| 21 | "19 form test files FuelRecordForm.*.test.tsx" (s8) | WRONG | 16 files match `components/__tests__/FuelRecordForm*` |
| 22 | UI primitives in components/ui (s8); CONTRIBUTING requires them | CONFIRMED | components/ui/{Button,Field,NumberInput,Dialog,Drawer,...}.tsx |
| 23 | Units: backend metric canonical, UnitSet :41, adding a UnitSet field needs a default_unit_prefs migration (s9) | CONFIRMED | constants/units.py:41,50-57 |
| 24 | Frontend UnitConverter :62, UnitFormatter :237, adapterFor :227 (s9) | CONFIRMED | exact |
| 25 | Units manifest gate: digest-pinned units.manifest.json + units-manifest-gate.yml; editing FuelRecordForm requires re-dispositioning (s9) | CONFIRMED | validate-units-manifest.ts header ("a digest forces explicit re-acknowledgement"); FuelRecordForm row at units.manifest.json:1527. Also units-gate.yml (not named) |
| 26 | i18n: English bundled, 8 other locales lazy over HTTP, fallbackLng 'en' :34; missing keys only warn (TRANSLATING :99); validate:translations package.json :16 (s10) | CONFIRMED | i18n.ts:27-47,34; public/locales/{de,fr,it,ms,pl,pt-BR,ru,uk}; TRANSLATING.md:97-99; package.json:16 |
| 27 | Migrations: custom runner, files 001-171, next 172, auto-run by init_db (s11) | CONFIRMED with correction | runner.py `_discover_migrations` sorts `*.py` stems; database.py:202-206. Highest is 171 and next is 172, but there are 170 files: 115 does not exist. Tracking is by file stem (schema_migrations), which matters for renumbering -> C23 |
| 28 | README rules :7, :32-75 (portable, inspect(), dialect DDL, idempotent, FATAL, upgrade(engine)/upgrade(conn)) (s11) | CONFIRMED | README.md:7, 26-73 |
| 29 | Forward-only: runner never calls downgrade; ~46 of 1xx raise NotImplementedError (158 :130); 144 prints "not supported" :59 (s11) | CONFIRMED | no `downgrade` in runner.py; 46 files in 1xx contain NotImplementedError; 158 raises at :131; 144 :59-61 |
| 30 | Migration tests use engine_for_migration conftest :79, PG skips without TEST_DATABASE_URL; templates 144/158 (s11) | CONFIRMED | conftest.py:79-110. Omissions: `tests/migrations/test_schema_parity.py` (model vs migration structural parity), `tests/migrations/test_migration_index.py` (INDEX.md must be regenerated), `_baseline.py` warning that running a migration after create_all of current models makes it a no-op -> C05, C23 |
| 31 | Child-table precedent service_visits -> service_line_items cascade (s11) | CONFIRMED | service_visit.py:65-69 (order_by id, not position), service_line_item.py:41-42 ondelete CASCADE |
| 32 | CI delegates to shared-workflows python-react-ci.yml@v1.7.3, Python 3.15, shards; PG explicit path list ci.yml :44-66 (s12) | CONFIRMED | ci.yml:18,21,26-32,44-66. Omission: `security-tripwire-script` (ci.yml:67) runs tools/authz_tripwire.py, which flags any POST handler reaching get_vehicle_or_403 without require_write -> C22 |
| 33 | tests/unit/test_pg_ci_path.py fails if a new top-level test file is not listed; use existing dirs (s12) | CONFIRMED | test_pg_ci_path.py `_test_roots`: top-level files and new top-level dirs (and pg_*_test.py) must be named in ci.yml; files in existing listed dirs ride in |
| 34 | docker-compose.test.yml postgres:16 sidecar, TZ Asia/Kolkata (s12) | CONFIRMED (wording) | postgres:16-alpine with server `timezone=Asia/Kolkata` (:21,:24), not a container TZ |
| 35 | ruff + pyright strict (pyproject 62-200), test_pyright_config, requires-python >= 3.15 (s12) | CONFIRMED | pyproject.toml:9, [tool.pyright] :78; tests/unit/test_pyright_config.py |
| 36 | generate:api -> openapi.json + api.generated.ts, CI "API Types Freshness" (s12) | CONFIRMED | package.json:38-40; CONTRIBUTING.md:54-59 |
| 37 | Existing ethanol: E85 enums, NHTSA mapping, VIN "K" flex autoref :88, frontend label :56; no ethanol % anywhere (s13) | CONFIRMED | constants/fuel.py:54,74,196; autoref.py:88; frontend constants/fuel.ts:56 |
| 38 | CONTRIBUTING: "Open a GitHub Discussion to propose a feature before building it" (s14) | CONFIRMED | CONTRIBUTING.md:90-92 (alternative: ask on Discord) |
| 39 | Analytics "need only parent totals"; tank % "same style as economy_periods" (s15) | WRONG (as applied) | economy_sequence (fuel_service.py:328-388) drops readingless fills before the first / after the last trusted full tank and all non-liquid fills; reusing it for tank tracking (contract C09 draft) skips real fuel. Fixed in C09 |

Totals: 36 CONFIRMED, 3 WRONG (#14 minor line refs, #21 test count, #39 economy_sequence
as the tank-tracking order). Five omissions recorded in the table feed contract changes:
FuelGradeEnum lacks E0/E15, CSV import corpus, schema parity + INDEX.md + pre-state
migration tests, security tripwire, CSV version shared by all CSVs.

Map section 16 (local test run) not re-run: environment claim, not a code claim.

## 2. Contract findings

BLOCKER = contract cannot be executed or graded as written. MAJOR = executable but would
build the wrong thing or fail a CI gate. MINOR = sharpen. All are fixed in contract.md
(see its "Review r1"); status column says what remains.

| ID | Sev | Finding | Fix in contract |
|---|---|---|---|
| F1 | BLOCKER | C02 parent price/cost undefined when components lack a cost or price, no rebate rule (rebate > gross?), and parent `fuel_grade` always NULL breaks "one component behaves like today". Untestable "hand-computed" case without the rule | C02 rewritten: cost_i from price, gross-average price_per_unit, rebate subtraction and 422, unpriced path, uniform-grade rule |
| F2 | BLOCKER | C09 used `economy_sequence` order, which drops readingless fills before the first/after the last full tank (fuel_service.py:339-341 docstring); and C10's recovery "fill equals capacity" never fires because remaining was not clamped (fills often exceed nominal capacity) | C09 own ordering, clamp remaining at 0; C10 recovery tied to Open decision 2 with a stated default |
| F3 | MAJOR | C05 fork-only `downgrade(engine)`: runner never calls downgrade, upstream is forward-only, schema_migrations keeps the 172 stamp after a downgrade, and the PR would ship dead code. Guarantee was not meaningful | Replaced by additive-only rule, old-image-runs-on-migrated-DB check, restore-backup rollback; downgrade() follows upstream convention |
| F4 | MAJOR | C05 test as drafted would pass vacuously: migration tests that start from create_all of current models make the migration a no-op (tests/migrations/_baseline.py docstring, the 054 bug). Also no schema-parity or INDEX.md criterion although CI tests enforce both | C05 pre-state requirement + create_all match; C23 INDEX.md, test_schema_parity |
| F5 | MAJOR | Station readings keyed by FuelGradeEnum, which has no E0 or E15 (constants/fuel.py:61-83): a US owner cannot log E0/E15 pumps | C20 `ETHANOL_PUMP_LABELS` vocabulary, FuelGradeEnum untouched |
| F6 | MAJOR | `POST /api/vehicles/{vin}/fuel/blend-plan` fails the CI security tripwire (MUTATING_METHODS includes post; authz_tripwire.py:51,371) unless it requires write or carries the read-only pragma; contract silent on who may use it and on component permissions on shared vehicles | C22 |
| F7 | MAJOR | C06 tolerance 0.38 L (0.1 US gal) is too loose to catch formula bugs in a deterministic function and is a US-gallon number (0.1 imp gal = 0.455 L); no rounding rule vs ScaledNumeric ROUND_HALF_UP columns; A+B may not sum to Fill | C06 0.001 L / 0.01 pp; C21 precision rules; B = Fill - rounded A |
| F8 | MAJOR | C17 edit semantics incomplete: `components: []`, rebate-only edit, recomputation of later tank % after an older fill is edited | C17 bullets + tests |
| F9 | MAJOR | C13 export round trip under-specified: JSON coverage test is per-section (needs a component spec), vehicle capacity column not exported, CSV corpus test needs the new header shape, import path must recompute parent; CSV version bump changes every CSV export | C13 rewritten |
| F10 | MAJOR | Vehicle `fuel_tank_capacity_liters` (map s15) had no criterion: no schema, form, validation or export assertion | C24 |
| F11 | MAJOR | C07: equal pumps and Fill <= 0 always "unreachable" even when target already equals the result | C07 branches |
| F12 | MINOR | C11 "household-visible like the address book" left delete rights, auth-off created_by, non-gas-station entries and cross-entry ids open | C11 |
| F13 | MINOR | C08 only tested gal vs L; imperial not covered; no manifest row named | C08 |
| F14 | MINOR | C01 grade/source validation and the 1-component case unclear; no cap on N | C01 |
| F15 | MINOR | C12 behaviour with no reading undefined | C12 |
| F16 | MINOR | C16 lacked the security tripwire; regenerated API types not tied to the same commit | C16 |
| F17 | MINOR | C18: the form's auto-total (FuelRecordForm units-manifest row describes it) would fight server-computed totals | C18 read-only totals |
| F18 | MINOR | Migration number can collide with upstream during daily rebase; tracking is by stem | C23 |
| F19 | MINOR | Open decision 2 ("unknown until a measured fill") contradicted C10 (needs an empty tank) | Decision 2 reworded to ask both halves |

Consistency with map: after edits, the contract's model diverges from map s15 in two
deliberate ways (components carry `pump_label` not `fuel_grade`; no real downgrade). The
generator should update map s15 in its next round or treat the contract as authoritative.

Scope v1 coverage after edits: multi-component fill-ups with volume-weighted E% (C01-C03),
fill-to-full calculator with unreachable handling (C06-C08), tank E% carried forward
(C09-C10), station readings per AddressBook station + label with newest-reading prefill
(C11-C12, C20), single-fuel unchanged (C04, C14, C18), metric internal units (C08, C21,
C24). Covered.

## 3. Verdict

APPROVE for moving to implementation, conditional on Isaac answering (or accepting the
defaults of) the 3 open decisions. Both blockers and all majors were repairable in the
contract text and are repaired in this round; every criterion now names a concrete test
file or command. Not graded: whether any of it works (nothing is built).

Next round should check: generator accepts or contests F3 (downgrade removal) and F5
(pump labels), updates map s15, and the first build round's eval reruns the map table's
line refs after the daily rebase.
