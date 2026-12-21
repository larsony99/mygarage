"""Evaluator r5 probe: prints which database the integration fixtures use."""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def test_ev5_dialect(db_session: AsyncSession) -> None:
    name = db_session.bind.dialect.name
    print(f"EV5-DIALECT={name}")
    assert name in ("sqlite", "postgresql")
