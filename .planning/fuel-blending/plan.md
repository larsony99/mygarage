# Fuel blending: plan

Owner: Isaac Larson (larsony99). Orchestrator: Sprinkles.
Fork: github.com/larsony99/mygarage. Upstream: github.com/homelabforge/mygarage.
Code branch: feat/fuel-blending (rebased daily onto upstream/main).
Planning branch: planning/fuel-blending (this orphan branch; never part of the PR).
Test instance: CT236 on audi, https://mygarage.thelarsons.vip, built from the fork (/opt/mygarage, compose build).

## Goal

Let a flex-fuel owner log fill-ups made of more than one fuel (e.g. E85 + E10),
see the real ethanol content in the tank, plan a pump split that hits a target
ethanol %, and keep a history of what each station's pumps actually contain.

## What already exists upstream (initial map, 2026-12-20)

- backend/app/models/fuel.py: FuelRecord (table fuel_records). One row per fill-up.
  Single quantity (liters, stored metric), cost, price_per_unit, fuel_type_used,
  fuel_grade, octane, is_full_tank, missed_fillup, notes.
- Stations are AddressBook entries: FuelRecord.station_address_book_id (FK) or
  station_name_freetext. Per-station stats already exist
  (schemas/address_book.py StationFuelStats / StationFuelKind).
- Fuel enums: backend/app/constants/fuel.py (FuelTypeEnum, FuelGradeEnum).
- Ingest/import: services/fuel_ingest.py, Fuelio and Drivvo importers.
- Internal units are metric; display converts. All new quantities must follow that.

Still to map (Phase 1): economy/analytics calcs, export/backup, Telegram fuel
command, homepage widget, frontend fill-up form, i18n layout, Alembic migration style,
test layout and how CI runs (SQLite and PostgreSQL).

## Scope v1

1. Multi-component fill-ups. A fill-up may contain N components, each with
   volume, price/unit, and actual ethanol % (not the label). Fill-up totals are sums;
   blended ethanol % is volume-weighted. A fill-up with one component behaves exactly
   like today.
2. Blend calculator. Inputs: target ethanol %, pump A % (e.g. station E85 reading),
   pump B % (E10/E0), tank capacity, current level (gauge fraction) and current tank %.
   Output: volume of each fuel for a fill to full, or "unreachable" with the closest
   achievable %. Fill-to-full: A = (Cap*T - Cur*Cur% - Fill*B%) / (A% - B%), Fill = Cap - Cur.
3. Tank ethanol tracking. Carry the tank's ethanol % forward fill to fill, using the
   previous tank %, the estimated remaining volume and the new components.
4. Station ethanol log. Dated readings per station (AddressBook entry) and grade:
   measured %, source (tester / label / assumed). Latest reading pre-fills the calculator.
   History shows seasonal blend changes.

Out of scope v1 (park for later): see Backlog.

## Backlog (not v1)

- Partial / fixed-gallon / fixed-dollar split planning ("I'm putting in $40 or 5 gal,
  what split?"). Isaac 2026-12-20: v1 calculator is fill-to-full only.
- Range-based level estimation from miles and MPG.
- E-content vs MPG analytics.

Separate PR: CarScope CSV importer (needs a real export from Isaac first).

## Phases

0. Infra: done 2026-12-20 (CT236, NetBox, NPM, fork build).
1. Code map: generator agent reads the code areas listed above and writes findings
   to map.md. No implementation.
2. Contract: generator drafts contract.md from this plan and map.md; a separate
   evaluator pushes back and edits; converge on disk. Isaac signs off on open decisions.
3. Build: generator implements on feat/fuel-blending against the contract;
   evaluator tries to break it each round (eval-rN.md). Nobody grades their own work.
4. Deploy to CT236 and migrate Isaac's CarScope data (after importer PR or script).
5. Real-world test for a few weeks; bugs into log.md.
6. Open upstream PR with screenshots, migration notes and test evidence.

Daily upkeep (cron, no agent): sync fork main to upstream, rebase feat/fuel-blending
onto upstream/main, push with --force-with-lease. On conflict: abort, do not push,
message Isaac. New upstream release tags are reported.

## Open questions for Isaac

1. Partial fills in v1? ANSWERED 2026-12-20: fill-to-full only (backlog).
2. Vehicle and tank size.
3. A CarScope CSV export (for the importer).
4. Ethanol tester: buy one, or log label/assumed values for now?
