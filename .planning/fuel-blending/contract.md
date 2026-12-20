# Fuel blending: contract (DRAFT, not yet negotiated)

Status: draft from the planner. Phase 2 replaces this with a negotiated version.
Each item must be checkable by a test or a reproducible manual step.

## Data model
- C01 A fill-up can store 1..N fuel components; each has volume (liters, metric internal),
  price per unit, and ethanol % (0 to 100, decimal).
- C02 Fill-up total volume = sum of component volumes; total cost = sum of component costs.
- C03 Blended ethanol % of a fill-up = sum(vol_i * pct_i) / sum(vol_i).
- C04 Existing fill-ups (no components) read, edit, export and compute exactly as before.
  No change to existing rows' values.
- C05 Migration is reversible (upgrade then downgrade leaves the schema as before) and
  runs on SQLite and PostgreSQL.

## Calculator
- C06 Fill-to-full split matches a hand calculation within 0.1 gal (0.38 L) on at
  least 10 fixed test cases, including empty tank, half tank, near-full tank.
- C07 Unreachable targets (target above pump A % or below pump B % at the current tank
  state) return an explicit unreachable result plus the closest achievable %, never a
  negative volume.
- C08 Inputs and outputs respect the user's unit setting (gal/L) via the existing
  conversion layer.

## Tank tracking
- C09 Tank % after a fill-up = (remaining_vol * prev_pct + sum(vol_i * pct_i)) /
  (remaining_vol + sum(vol_i)), with remaining volume from the logged level or
  capacity minus the fill when it was a full fill.
- C10 Missed fill-ups break the chain and mark the tank % as unknown until the next
  full fill.

## Station ethanol log
- C11 Readings are stored per AddressBook station and grade with date, %, and source
  (tester/label/assumed); history is kept, ordered by date.
- C12 The calculator defaults pump A % to the station's newest reading for that grade.

## Compatibility and quality
- C13 Export/backup/restore, Fuelio and Drivvo imports, the Telegram fuel command and
  the homepage widget keep working (existing tests pass; new tests cover components).
- C14 Economy/MPG uses total volume.
- C15 New UI strings have i18n keys; English text present, other locales fall back.
- C16 Full upstream test suite, lint and type checks pass on the branch.
