from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.models import AbuseRateLimitBucket, SandboxGeneration
from app.seeds.sandbox import verify_seed_state


def test_clean_demo_refuses_data_outside_the_seed_report(seeded_api_engine: Engine) -> None:
    now = datetime.now(UTC)
    with Session(seeded_api_engine) as session:
        session.add(
            SandboxGeneration(
                generation_id=uuid4(), started_at=now, expires_at=now + timedelta(hours=1)
            )
        )
        session.flush()
        verify_seed_state(session)
        # Even a single non-content row from the preceding generation is unsafe.
        session.add(
            AbuseRateLimitBucket(
                operation="sandbox_entry",
                dimension="network",
                subject_digest="a" * 64,
                window_started_at=now,
                expires_at=now + timedelta(seconds=60),
                request_count=1,
            )
        )
        session.flush()
        with pytest.raises(ValueError, match="Unexpected data"):
            verify_seed_state(session)


def test_clean_demo_never_repairs_an_unseeded_database(migrated_engine: Engine) -> None:
    with Session(migrated_engine) as session:
        session.execute(text("SET TRANSACTION READ ONLY"))
        with pytest.raises(ValueError, match="Incomplete demo"):
            verify_seed_state(session)
