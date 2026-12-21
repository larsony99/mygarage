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
  - [x] Eval of build r2 (evaluator r4, 2026-12-20): calculator + blend-plan APPROVE; tank
    chain F9 MAJOR (restart rule is a guess), MINOR F10/F11/F12; sensor-confirmed tank %
    proposal. eval-r4.md.
  - [x] Contract Review r5 (planner-of-record, 2026-12-20): Isaac approved the evaluator r4
    proposal; F9 resolved by owner decision (planning 484d7f7d).
  - [x] Build r3 (generator, 2026-12-20): sensor-confirmed tank % (column folded into
    migration 172), no-guess chain, F10/F11/F12, eval-r4 tests adopted;
    feat/fuel-blending c399bf82..c44ec1b5 (4 commits, pushed). Both DB legs: only the 7 known
    environment failures.
  - [x] Eval of build r3 (evaluator r5): feature APPROVE; F13 MAJOR rebase/migration-number
    hazard (renumber 172 -> 174 at the upstream rebase, add numbering guard), F14/F15 MINOR
    (eval-r5.md)
  - [x] Generator r4 (2026-12-20): rebased onto upstream/main e0a91b6b, fork migration
    renumbered 172 -> 174 (F13, own commit af8ac965) + eval-r5 numbering guard adopted,
    F14 strict (imports row-error a sensor % past 2 dp), F15 assertion restored, openapi.json
    regenerated. Head 78ca4014, pushed to `rebase/feat-fuel-blending` only: the
    force-with-lease push to feat/fuel-blending was blocked by the unattended-approval
    gate, so feat/fuel-blending is STILL c44ec1b5 (pending: run the force-with-lease push
    by hand). Both DB legs: only the 7 known environment failures.
  - [ ] Build r4: frontend (C08 UI, C12 editor prefill, C15, C18 incl. the sensor field,
    C24 form), C19 manual
- [ ] Phase 4 deploy + data migration
- [ ] Phase 5 real-world test
- [ ] Phase 6 upstream PR

## Status per contract ID (build r1 + r2 + r3)

done = built and covered by a passing test on CT236 (SQLite and PG legs).

| ID | Status | Notes |
|---|---|---|
| C01 | done | create/update/get/list carry `components`; every listed 422 case tested (test_fuel_components.py) |
| C02 | done | cost_i, liters sum, priced/unpriced, rebate incl. 422, price_per_unit gross average, fuel_grade rule; sent parent values overwritten. r2: computed liters/gross/price bounded (9999.999 L, MONEY_MAX, UNIT_PRICE_MAX) -> 422 on create, edit (atomic) and a JSON import row error, both DBs; label grade only on unset or petrol-family fuel_type_used (diesel etc. -> NULL) |
| C03 | done | `blend_ethanol_pct` on FuelRecordResponse; pure cases in tests/unit/services/test_fuel_blend.py |
| C04 | partial | frozen single-fuel dict carries the r5 keys (`tank_ethanol_computed_pct`, `tank_ethanol_confirmed_pct`: null); suite green bar 7 env failures. r3 test edits: registries/header lists for the new column + the contract-driven restart flips (log.md) |
| C05 | partial | (r4: renumbered to migration 174) migration 172 now also adds `fuel_records.tank_ethanol_confirmed_pct` NUMERIC(5,2) (folded, unreleased); test_172 covers it incl. a rerun on the earlier 172 shape; PG leg ran. Manual old-image boot check (C19) not done |
| C06 | done (backend) | r3: current-% default = newest fill's sensor value (`source sensor`, fuel_record_id), else computed (`tank_history`), else 422 current_pct |
| C07 | done | r3: reachable = abs(rounded result - target) <= 0.01 in every branch (F10/F11); eval sweep reference updated, 1200 cases |
| C08 | partial | API is litres-only (US-gal 56.781 L case in the pure table); UI conversion + units manifest are frontend (build r3) |
| C09 | done | r3: tank_ethanol_chain (effective + computed); F12 no-amount missed fill classified by record/vehicle fuel type (is_tank_fill) |
| C10 | done | r5: optional tank_ethanol_confirmed_pct overrides + seeds; no restart guess (NULL until confirmed or remaining == 0); 422 out of 0-100/>2 dp/on kWh-propane; read-share 403; pure + route + 600-seq confirmed sweep |
| C11 | done | CRUD + `?pump_label=` + `?newest=true` lookup; all listed tests |
| C12 | partial | blend-plan pump % default from the newest (station, label) reading with reading_id/read_on, typed wins, no reading -> 422; components-editor prefill is frontend |
| C13 | partial | JSON v11 + CSV v10 carry `tank_ethanol_confirmed_pct` / `Tank Ethanol Confirmed (%)` and import back (JSON and CSV round-trip tests); r4 (F14): both importers row-error a value past 2 dp, same rule as the API 422 (parity tests on 8 values); no version bump (both unreleased, this branch). Import docs/help text not updated |
| C14 | done | test_economy_uses_the_totals; economy_periods/economy_sequence untouched |
| C15 | not started | no UI this round |
| C16 | partial | r4: ruff format --check (1464 files) + ruff check clean, pyright 0 errors (1876 warnings, upstream code added), authz tripwire no findings, openapi.json regenerated (HTTPBearer dropped on the ethanol-reading routes, as upstream #342), api.generated.ts unchanged. Frontend gates/e2e still not run (no bun) |
| C17 | done | plus test_editing_an_earlier_fill_moves_a_later_one (edit and delete of fill 1 move fill 2) |
| C18 | not started | no UI this round (r5 adds the optional sensor field) |
| C19 | not started | manual |
| C20 | done | ETHANOL_PUMP_LABELS, each label + unknown 422 + grade mapping tested; FuelGradeEnum unchanged |
| C21 | done | calculator half-up litres case (10.0005 -> 10.001), B = Fill - rounded A sum check, no-float test covers the new code |
| C22 | done | blend-plan: read-share 200, unrelated 403/404, writes nothing; `# tripwire: read-only`, tripwire no findings |
| C23 | done | r4: rebased onto upstream/main e0a91b6b (172_auth_sessions, 173_two_factor); fork migration is now `174_add_fuel_blending` (test_174), INDEX.md regenerated, no REPLACES; tests/migrations/test_ev5_migration_numbering.py guards duplicate numbers |
| C24 | partial | backend schema/validation (0 < x <= 2000), set/clear/0/negative tests, JSON export. Vehicle form, gal input and units-manifest row are frontend |
