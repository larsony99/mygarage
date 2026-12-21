"""Evaluator r5: no two migration files share a number (C23).

The runner orders by file stem and tracks by stem, so a duplicate number (fork
172_add_fuel_blending next to upstream 172_auth_sessions) is not an error to it, and
INDEX.md / parity tests pass with one. This test is the gate that does notice.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

_MIG_DIR = Path(__file__).resolve().parents[2] / "app" / "migrations"


def test_ev5_migration_numbers_are_unique() -> None:
    numbers = Counter(
        m.group(1) for p in _MIG_DIR.glob("*.py") if (m := re.match(r"^(\d{3})_", p.name))
    )
    dupes = {n: c for n, c in numbers.items() if c > 1}
    assert not dupes, f"duplicate migration numbers: {dupes}"
