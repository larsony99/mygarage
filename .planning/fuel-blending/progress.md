# Progress

- [x] Phase 0 infra: CT236, NetBox, NPMplus, fork build (2026-12-20)
- [x] Fork + branches: feat/fuel-blending (code), planning/fuel-blending (docs)
- [x] plan.md, draft contract.md
- [ ] Daily rebase job
- [x] Phase 1 code map (map.md, generator r1, 2026-12-20)
- [x] Phase 2 negotiated contract + Isaac sign-off
  - contract.md: generator draft r1, evaluator r1 edited (eval-r1.md, verdict APPROVE)
  - 3 open decisions RESOLVED by Isaac 2026-12-20 (fill-to-full only; entered E% used
    as is, no unknown-until-measured state; Discussion already posted); contract
    "Review r4" adjusts C06, C09, C10
- [ ] Phase 3 build / evaluate rounds
  - [x] Build r1 (generator, 2026-12-20): decision-independent backend slice,
    feat/fuel-blending 8b8bddf8..72405898 (4 commits, pushed).
  - [x] Eval of build r1 (evaluator r2, 2026-12-20): REVISE, 2 MAJOR (F1 litre cap
    bypass breaks the JSON round trip, F2 computed cost past MONEY_MAX on SQLite); see
    eval-r2.md. Disputes all accepted, contract.md "Review r2".
  - [x] Build r1 fix (generator r2, 2026-12-20): F1/F2 bounds and the F5 grade rule in
    fuel_blend.blend_totals, eval-r2 tests adopted; feat/fuel-blending 72405898..9dd2263c
    (2 commits, pushed). Both DB legs: only the 7 known environment failures.
  - [x] Eval of fix r2 (evaluator r3, 2026-12-20): APPROVE for the decision-independent
    slice; F1/F2/F5 verified on SQLite and PG; new MINOR F8 (legacy non-canonical
    fuel_type_used loses the label grade on edit) + INFO F9, both for build r2; diesel
    vehicle with unset fuel_type_used ruled acceptable for v1 (C02/C18 wording). eval-r3.md.
  - [x] Build r2 (generator, 2026-12-20): F8 fix + eval-r3 tests adopted, fill-to-full
    calculator + POST blend-plan (C06/C07/C12 backend/C21/C22), tank_ethanol_pct
    (C09/C10, C17 recompute); feat/fuel-blending 9dd2263c..c399bf82 (4 commits).
    Both DB legs: only the 7 known environment failures.
  - [ ] Eval of build r2 (evaluator r4)
  - [ ] Build r3: frontend (C08 UI, C12 editor prefill, C15, C18, C24 form), C19 manual
- [ ] Phase 4 deploy + data migration
- [ ] Phase 5 real-world test
- [ ] Phase 6 upstream PR

## Status per contract ID (build r1 + r2)

done = built and covered by a passing test on CT236 (SQLite and PG legs).

| ID | Status | Notes |
|---|---|---|
| C01 | done | create/update/get/list carry `components`; every listed 422 case tested (test_fuel_components.py) |
| C02 | done | cost_i, liters sum, priced/unpriced, rebate incl. 422, price_per_unit gross average, fuel_grade rule; sent parent values overwritten. r2: computed liters/gross/price bounded (9999.999 L, MONEY_MAX, UNIT_PRICE_MAX) -> 422 on create, edit (atomic) and a JSON import row error, both DBs; label grade only on unset or petrol-family fuel_type_used (diesel etc. -> NULL) |
| C03 | done | `blend_ethanol_pct` on FuelRecordResponse; pure cases in tests/unit/services/test_fuel_blend.py |
| C04 | partial | frozen single-fuel dict test passes incl. the r2 `tank_ethanol_pct: null` key; suite green bar 7 env failures. Build r2 edited one more registry (test_response_contract COMPUTED_VOCAB) |
| C05 | partial | migration 172 + test_172 (171-state schema built by hand, idempotent, rows/columns/indexes unchanged, cascades, create_all match), PG leg ran. Manual old-image boot check (C19) not done |
| C06 | done (backend) | plan_fill_to_full, 19 table cases + exact/grain/sum/bad-input tests; POST blend-plan with vehicle/tank/station defaults, inputs_used echo, named-missing 422s |
| C07 | done | above/below both, tank too rich, equal pumps both ways, full, over-full (pure); unreachable via route |
| C08 | partial | API is litres-only (US-gal 56.781 L case in the pure table); UI conversion + units manifest are frontend (build r3) |
| C09 | done | tank_ethanol_pcts (date, time, odometer, id order; full precision, round at output); tank_ethanol_pct on get/list/create/edit |
| C10 | done | per r4: NULL for no capacity, missed fill, no entered E%, partial without gauge; restart at the next fill; tested pure + route |
| C11 | done | CRUD + `?pump_label=` + `?newest=true` lookup; all listed tests |
| C12 | partial | blend-plan pump % default from the newest (station, label) reading with reading_id/read_on, typed wins, no reading -> 422; components-editor prefill is frontend |
| C13 | partial | JSON v11 (nested components, tank level, vehicle capacity, import recomputes via blend_totals), CSV v10 (Blend Ethanol %, Tank Level Before %), v10 CSV corpus shape, round-trip test. r2: anything create accepts round-trips (eval test_c13_whatever_create_accepts_round_trips passes both DBs). Import docs/help text not updated |
| C14 | done | test_economy_uses_the_totals; economy_periods/economy_sequence untouched |
| C15 | not started | no UI this round |
| C16 | partial | r2: ruff format --check (1440 files) + ruff check clean, pyright 0 errors (1865 warnings, unchanged), tripwire no findings, openapi.json + api.generated.ts regenerated (export + openapi-typescript 7.13.0, both reproduce the committed files byte-for-byte on the base). Frontend gates/e2e still not run (no bun) |
| C17 | done | plus test_editing_an_earlier_fill_moves_a_later_one (edit and delete of fill 1 move fill 2) |
| C18 | not started | no UI this round |
| C19 | not started | manual |
| C20 | done | ETHANOL_PUMP_LABELS, each label + unknown 422 + grade mapping tested; FuelGradeEnum unchanged |
| C21 | done | calculator half-up litres case (10.0005 -> 10.001), B = Fill - rounded A sum check, no-float test covers the new code |
| C22 | done | blend-plan: read-share 200, unrelated 403/404, writes nothing; `# tripwire: read-only`, tripwire no findings |
| C23 | done | INDEX.md regenerated, test_migration_index + test_schema_parity pass; 172 is still the next free number on upstream/main (f7424363) |
| C24 | partial | backend schema/validation (0 < x <= 2000), set/clear/0/negative tests, JSON export. Vehicle form, gal input and units-manifest row are frontend |
