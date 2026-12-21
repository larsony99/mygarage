# Evaluator r4: fill-to-full calculator, tank ethanol % chain, blend-plan endpoint

Scope: feat/fuel-blending 9dd2263c..c399bf82 (14154538, dd8a5ebc, 4007676a, c399bf82),
against contract.md (planning 83ae5dce) incl. "Open decisions (RESOLVED)" 1-2 and the
owner input received mid-round (below). Evaluator did not write this code. Fresh clone
`~/.hermes/cache/scratch/mg-eval4`; no commits to the feat branch.

## Verdict

**CHANGES REQUIRED (contract first), split:**

- Calculator (C06/C07/C21) and blend-plan endpoint (C06/C12/C22): **APPROVE**. Bit-exact
  match with an independent exact-rational reference on 1200 randomized cases; every
  permission, prefill and 422 probe behaves. Two MINORs (F10, F11), neither blocks.
- Tank chain (C09/C10): implements the contract text exactly (600 random sequences match
  the reference), but the contract's restart rule is a guess and conflicts with Isaac's
  decision 2 and his sensor-confirmation model: **F9 MAJOR**. Needs the contract change
  proposed below (Isaac's OK), then a generator round. Do not merge the chain as is.

## Owner input this round (Isaac, relayed mid-round)

The tank's real ethanol % is confirmed with the car's flex-fuel sensor after a fill, and
that confirmed value is what the calculator should use as the current tank % next time.
Likely contract change pending his OK: an optional per-fill sensor-confirmed tank ethanol
% that overrides the computed value for that fill and seeds the next. Rulings (a)-(d) are
judged against that model. Nothing implemented.

## Runs (CT236, /root/mg-eval4, compose -p mgeval4, existing mygarage-test:local image)

Runner `eval-r4-tests/ev4run.sh`. Tree = `git archive c399bf82 backend docker-compose.test.yml`
plus the three eval-r4 test files. No dependency change in the range, so no image rebuild.

| Run | Files | Result |
|---|---|---|
| Evaluator files, SQLite | test_ev4_calc_sweep (1200 calc + 600 chain + probes) + test_fuel_blending_eval_r4 | `1822 passed in 2.13s` |
| Fuel set, SQLite | eval-r4 files + test_fuel_components + test_import_json_fuel_components + unit test_fuel_blend + test_station_ethanol_readings + eval_r2 + eval_r3 + unit/schemas/test_response_contract | `2089 passed in 5.20s` |
| Fuel set, PG 16 | same | `2089 passed in 5.15s` |
| Dialect probe | test_ev4_dialect_probe -s | `EV4-DIALECT=postgresql` (PG leg, with sweep+r4+components+readings: `1913 passed`); `EV4-DIALECT=sqlite` on the SQLite leg |
| Wider regression, SQLite | routes/test_fuel*, test_import*, test_export*, test_station_ethanol_readings, unit/services/test_fuel*, the sweep, tests/unit/schemas | `5936 passed, 4 skipped in 43.48s` |
| Wider regression, PG 16 | same | `5934 passed, 6 skipped in 39.36s` |
| authz tripwire (Mac) | `python3 backend/tools/authz_tripwire.py` | `authz-tripwire: no findings` |

Live `/opt/mygarage` / container `mygarage` not touched (`Up 4 hours (healthy)` after).
CT236 memory 4096 for the runs; the first restore hit `CT is locked (backup)` (a vzdump was
running), retried until the lock cleared: `pct config 236` -> `memory: 2048`. Stack
`down -v`, `/root/mg-eval4` removed.

## Per ID

| ID | Result | Evidence |
|---|---|---|
| C06 formula + split | PASS | 1200-case sweep (seed 20261220): fill_l, pump_a_l, pump_b_l, result_pct and reachable equal the reference exactly (Fraction maths, own half-up). Coverage: 150 empty, 150 full, 150 near-full (cap-0.001), half tanks, 134 equal-pump, 188 target==current, targets above both / below both pumps, 0 and 100 % pumps. API hand cases: 60/30@10, 85/10, T40 -> 24.000/6.000; gauge 33.33 % of 45.43 L -> current 15.142, fill 30.288, A 12.115, B 18.173, result 30.00 |
| C06 defaults/inputs_used | PASS | cap from vehicle (`source vehicle`), gauge -> litres q 0.001 (`source gauge`), current % from newest fill (`tank_history`, fuel_record_id), pump % from readings with reading_id/read_on; typed values win |
| C06 422s | PASS | empty body, target 3 dp, current_l 4 dp, cap > 2000, station_id "abc", label e20, gauge without any capacity (`Missing: cap_l`), target only -> `Missing: cap_l, current_level_pct or current_l, current_pct, pump_a_pct, pump_b_pct`; generator's 10-row bad-input table and 5 missing rows pass |
| C07 edge cases | PASS (F10, F11 MINOR) | no negative volume in any of 1200 cases; full/over-full -> zeros, closest = current; equal pumps all on A; unreachable -> all-A or all-B, whichever is nearer (reference picks by distance, code by sign of A: identical on every case) |
| C06 (c) closest_pct | PASS | `closest_pct == result_pct` asserted on all 1200 cases |
| C21 precision | PASS | litres exponent -3, percents -2 on every case; `pump_a_l + pump_b_l == fill_l` exactly on every case; all Decimal |
| C09 chain maths | PASS vs text | 600 random sequences (1-12 fills, shuffled ids, many same-date fills, half with times, odometer gaps, full/partial/gauge/missed/no-E%): `tank_ethanol_pcts` equals the exact reference within the 0.005 rounding grain on every value |
| C09/C17 recompute via API | PASS | 50 L tank: 10 -> 40 -> 16; edit fill 1 to E20 -> 20/45/18; delete fill 2 -> f3 8; insert an older-dated fill created last -> 30, f3 12; move fill 1's date after f3 -> 70/28/20; clear capacity -> all null; restore -> back. Get and list agree on every record |
| C09 ordering | PASS | same date: 08:00 before 18:00 though created in reverse (12.50, 41.67); same date no time: odometer decides (61.11, 40.74) |
| C10 NULL triggers | PASS vs text, see ruling (a) | no-gauge partial, component without ethanol_pct, missed fill -> null; giving the partial a gauge after the fact recomputes it (34.00) and the next fill (22.00) |
| C10 restart | FAIL vs decision 2 -> F9 MAJOR | after each NULL the next full fill with 30 L of unknown fuel left reports its own blend % (10.00, 50.00); deleting the first fill makes the second report 50.00 with 30 L unknown |
| C09 (d) liquid fills | PASS (F12 MINOR) | PHEV: a kWh charge between two petrol fills is skipped, null itself, chain continues (20 -> 50) |
| C12 newest reading | PASS | same-day tie -> higher id (72 over 70); other label (E15, newer) and other station (newer) ignored; label case-insensitive (`e10`); delete newest -> falls back to the same-day earlier one; A = 1800/62 -> 29.032 / 0.968 |
| C22 permissions | PASS | owner, read-share, write-share 200 with identical plans; lower-case VIN 200; unrelated user 403/404; no auth 401; read-share POST fill 403; nonexistent VIN 403/404; no fuel row or reading written; tripwire no findings |
| C04 test-edit rule | PASS | `git diff --numstat 9dd2263c c399bf82 -- '*test*'`: eval_r3 `452 0`, test_fuel_components `430 2`, test_response_contract `6 0`, test_fuel_blend `291 1`. The 3 deleted lines are two module docstrings (widened scope) and one import line (`func, select` -> `delete, func, select`); no assertion removed |
| c399bf82 registry | PASS (legitimate) | adds `("BlendPlanInputUsed","source") -> app.services.blend_plan.plan_blend`, "a constant per branch" to COMPUTED_VOCAB. Checked plan_blend: every `source` is a literal (request/vehicle/gauge/tank_history/station_reading); the registry's own guard (`COMPUTED_VOCAB entry names a function that exists`) and `test_every_vocabulary_field_is_accounted_for` pass. That is C04(iii), not a weakening |

## Findings

- **F9 MAJOR, C10 restart rule is a guess.** When there is no previous tank % (the first
  liquid fill, or the one after a NULL) and fuel is already in the tank, the code (as C10
  says) counts that leftover fuel at the new fill's own E%. That is an invented number, the
  thing decision 2 says the app must not do, and the calculator then uses it as its default
  current %. Measured: in the random sweep 2024 of 2944 non-null values exist only because
  of this rule (`EV4-RESTART`); a single head-of-chain guess colours every later value
  until the tank is run to 0. Fix: the contract change below; then the generator's tests
  that encode the restart (`test_editing_an_earlier_fill_moves_a_later_one` last step,
  `test_fill_without_entered_pct_is_null_and_the_next_restarts`, the restart rows in
  test_fuel_blend.py) change with it (a legitimate contract-driven edit, list it in the
  round) and my `test_null_triggers_and_restarts` / out-of-order expectations flip to null.
- **F10 MINOR, reachable tolerance is inconsistent.** Same tank result, different flag: 60 L,
  30 L at 10 %, target 47.51: pumps 85/10 -> all-A, result 47.50, `reachable false`; pumps
  85/85 -> same 47.50, `reachable true`; full tank at 47.50 -> `reachable true`
  (`EV4-TOL`). C07 says A > Fill -> false, the schema says "within 0.01 points". Fix: in
  the unreachable branches set `reachable = |exact endpoint % - target| <= 0.01`, and say
  so in C07.
- **F11 MINOR, reachable plan can miss on tiny tanks.** Rounding A to 0.001 L moves the
  result by up to 0.0005 x |A%-B%| / cap pp, so below ~5 L with a 100 pp pump spread a
  `reachable: true` plan lands > 0.01 pp off: worst 0.46 pp at cap 0.107 L
  (`EV4-SMALLTANK`). Irrelevant for cars; matters for small-engine tanks. Fix: compute
  `reachable` from the rounded result, or document the bound.
- **F12 MINOR, (d) a missed fill with no amount counts as petrol.** On a PHEV or LPG
  bi-fuel vehicle a `missed_fillup` record with no amounts (a skipped charge or LPG fill)
  is classed liquid and nulls the petrol chain. Under the sensor model the next confirmed
  value repairs it, so low impact; otherwise classify a no-amount missed record by the
  vehicle's fuel type or skip it when the vehicle has no tank capacity.
- INFO: a typed `cap_l` on a vehicle with no stored capacity still 422s `current_pct`
  (history can't be computed, C10 says so). Fine; the UI should explain it.
- INFO: `build_fuel_response` recomputes the vehicle's whole chain per single read: O(n)
  per GET/POST/PUT, list does it once. Fine at garage scale.

## Rulings on the generator's planner rulings

Judged against decision 2 ("the app does not guess; the owner checks with the flex-fuel
sensor and edits") and the sensor-confirmed model.

- **(a) NULL for a fill with no entered E% and for a partial without a gauge: UPHELD.**
  Both are "can't be computed" (unknown added %, unknown leftover volume), not guesses. A
  `label default such as E10 = 10` counts only when it is in the row, which matches "what
  the user enters". Under the sensor model a confirmed value on such a fill overrides the
  NULL.
- **(b) Restart at the fill's own % after a NULL (and at the chain head): REJECTED (F9).**
  It is a guess about the leftover fuel. Do not replace it with a "near-empty" threshold
  either; any threshold is also a guess. The chain resumes only at (1) a fill with a
  sensor-confirmed value, or (2) a fill with nothing left in the tank (`remaining == 0`: a
  full fill whose litres reach capacity, or a gauge reading of 0), which is exact. Until
  then the value is NULL and the calculator 422s `current_pct`, so the owner types the
  sensor reading (already supported, `source: request`).
- **(c) closest_pct always equals result_pct: UPHELD.** Correct in every branch (1200/1200).
  The field is redundant; keep it for the response contract. Fix F10 alongside.
- **(d) Liquid fill = liters > 0, or a missed fill that isn't kWh/propane: UPHELD with
  F12.** kWh-only and propane-only records are skipped correctly.

## Proposed contract wording (pending Isaac's OK; not implemented)

Add to C05 (same unreleased migration, or the next number per C23): nullable
`fuel_records.tank_ethanol_confirmed_pct` Numeric(5,2), 0-100, no server default.

Replace C10's restart paragraph with:

> C10 (r5, owner's sensor model) A fill may carry `tank_ethanol_confirmed_pct`: the tank's
> ethanol % the car's flex-fuel sensor showed after that fill. It is optional, allowed on
> any liquid fill including a `missed_fillup`, and changes no component or parent total.
> Per fill, in C09 order: if confirmed is set, the fill's tank % is the confirmed value;
> otherwise it is the C09 computed value. The value carried to the next fill is that
> effective value. The computed value is NULL when: the vehicle has no tank capacity; the
> fill is a `missed_fillup`; the fill has no entered E%; a partial fill has no gauge
> reading; or fuel was left in the tank (remaining > 0) and the previous fill has no
> effective value (including the first liquid fill). A fill with nothing left in the tank
> (remaining == 0) starts the chain at its own blend %. The app never assumes the
> leftover fuel's E%. FuelRecordResponse carries `tank_ethanol_pct` (effective),
> `tank_ethanol_computed_pct` (the C09 value, null as above, shown so the owner can see
> drift) and `tank_ethanol_confirmed_pct`. Editing or clearing a confirmed value, or any
> earlier fill, moves every later value on the next read.
> Verify: test_fuel_blend.py and test_fuel_components.py: first fill with leftover fuel ->
> NULL; NULL then an unconfirmed fill -> NULL; NULL then a confirmed fill -> the confirmed
> value, and the next fill computes from it; a confirmed value overriding a computed one;
> confirmed on a missed fill seeds the next; remaining == 0 restarts; clearing the
> confirmed value reverts; 422 outside 0-100 or > 2 dp; read-share cannot set it.

Change C06's default sentence to:

> The current-% default is the newest liquid fill's effective tank % (C10): its
> `tank_ethanol_confirmed_pct` when set (`inputs_used.current_pct.source = "sensor"`,
> with `fuel_record_id`), else its computed value (`"tank_history"`). When neither exists
> the route 422s naming `current_pct` unless the user types it.

C13: the new column goes in the vehicle JSON export (v11) and the fuel CSV (v10 header,
`tank_ethanol_confirmed_pct`), and imports back. C18: the fill form gets one optional
"Sensor reading after fill (E%)" field.

## Evaluator files

`eval-r4-tests/`: `test_ev4_calc_sweep.py` (unit: exact reference, 1200-case calculator
sweep, 600-sequence chain sweep, F10/F11 probes, restart count), `test_fuel_blending_eval_r4.py`
(integration: chain edit/delete/insert/re-date/capacity, same-date ordering, NULL triggers,
PHEV kWh skip, permissions, newest reading per label, gauge/units, 422s),
`test_ev4_dialect_probe.py`, `ev4run.sh`. The F9-dependent expectations (restart values)
assert current behaviour and must flip when C10 r5 lands.
