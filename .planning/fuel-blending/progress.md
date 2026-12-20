# Progress

- [x] Phase 0 infra: CT236, NetBox, NPMplus, fork build (2026-12-20)
- [x] Fork + branches: feat/fuel-blending (code), planning/fuel-blending (docs)
- [x] plan.md, draft contract.md
- [ ] Daily rebase job
- [x] Phase 1 code map (map.md, generator r1, 2026-12-20)
- [ ] Phase 2 negotiated contract + Isaac sign-off
  - contract.md: generator draft r1, evaluator r1 edited (eval-r1.md, verdict APPROVE)
  - 3 open decisions for Isaac listed in contract.md (still open)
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
  - [ ] Build r2: calculator (C06-C08, C21 calc part), tank % (C09-C10), frontend
    (C08, C12, C15, C18, C24 form), after Isaac answers the open decisions
- [ ] Phase 4 deploy + data migration
- [ ] Phase 5 real-world test
- [ ] Phase 6 upstream PR

## Build r1 status per contract ID

done = built and covered by a passing test on CT236 (SQLite and PG legs).

| ID | Status | Notes |
|---|---|---|
| C01 | done | create/update/get/list carry `components`; every listed 422 case tested (test_fuel_components.py) |
| C02 | done | cost_i, liters sum, priced/unpriced, rebate incl. 422, price_per_unit gross average, fuel_grade rule; sent parent values overwritten. r2: computed liters/gross/price bounded (9999.999 L, MONEY_MAX, UNIT_PRICE_MAX) -> 422 on create, edit (atomic) and a JSON import row error, both DBs; label grade only on unset or petrol-family fuel_type_used (diesel etc. -> NULL) |
| C03 | done | `blend_ethanol_pct` on FuelRecordResponse; pure cases in tests/unit/services/test_fuel_blend.py |
| C04 | partial | frozen single-fuel dict test passes; suite green bar 7 env failures that also fail on v3.12.1 in CT236. `tank_ethanol_pct` key not added (C09 not built). More existing tests had to change than C04 allows (see log) |
| C05 | partial | migration 172 + test_172 (171-state schema built by hand, idempotent, rows/columns/indexes unchanged, cascades, create_all match), PG leg ran. Manual old-image boot check (C19) not done |
| C06 | not started | out of scope this round |
| C07 | not started | out of scope this round |
| C08 | not started | out of scope this round |
| C09 | not started | out of scope this round (needs decision 2) |
| C10 | not started | out of scope this round (needs decision 2) |
| C11 | done | CRUD + `?pump_label=` + `?newest=true` lookup; all listed tests |
| C12 | not started | frontend + blend-plan; backend newest-reading lookup exists (C11) |
| C13 | partial | JSON v11 (nested components, tank level, vehicle capacity, import recomputes via blend_totals), CSV v10 (Blend Ethanol %, Tank Level Before %), v10 CSV corpus shape, round-trip test. r2: anything create accepts round-trips (eval test_c13_whatever_create_accepts_round_trips passes both DBs). Import docs/help text not updated |
| C14 | done | test_economy_uses_the_totals; economy_periods/economy_sequence untouched |
| C15 | not started | no UI this round |
| C16 | partial | ruff format/check, pyright (0 errors), backend pytest SQLite + PG, tripwire, openapi.json + api.generated.ts regenerated in the schema commits. Frontend gates (bun lint/type-check/test, units manifest, e2e) not run: no bun here; frontend source unchanged except generated types |
| C17 | partial | omit/replace/[]/rebate-only/delete/vehicle delete tested; the "older fill edit moves later tank %" test waits for C09 |
| C18 | not started | no UI this round |
| C19 | not started | manual |
| C20 | done | ETHANOL_PUMP_LABELS, each label + unknown 422 + grade mapping tested; FuelGradeEnum unchanged |
| C21 | partial | component math in Decimal, half-up rounding cases, no-float test; calculator rounding parts wait for C06 |
| C22 | partial | read-share sees components, PUT/POST 403, write-share 200, unrelated 403/404; blend-plan part waits for C06 |
| C23 | done | INDEX.md regenerated, test_migration_index + test_schema_parity pass; 172 is still the next free number on upstream/main (f7424363) |
| C24 | partial | backend schema/validation (0 < x <= 2000), set/clear/0/negative tests, JSON export. Vehicle form, gal input and units-manifest row are frontend |
