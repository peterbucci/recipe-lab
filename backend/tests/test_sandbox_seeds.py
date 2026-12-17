from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.models import AbuseRateLimitBucket, SandboxGeneration
from app.seeds import load_bundled_catalog, seed_catalog
from app.seeds.sandbox import verify_seed_state


@pytest.fixture
def fresh_demo_engine(empty_postgres_engine: Engine, alembic_config: Config) -> Engine:
    # Shared API schemas may contain committed rows from earlier workflows.
    # A reset starts with a freshly migrated, isolated schema every time.
    with empty_postgres_engine.begin() as connection:
        alembic_config.attributes["connection"] = connection
        command.upgrade(alembic_config, "head")
    return empty_postgres_engine


def test_clean_demo_refuses_data_outside_the_seed_report(fresh_demo_engine: Engine) -> None:
    now = datetime.now(UTC)
    with Session(fresh_demo_engine) as session, session.begin():
        session.add(
            SandboxGeneration(
                generation_id=uuid4(), started_at=now, expires_at=now + timedelta(hours=1)
            )
        )
        seed_catalog(session, load_bundled_catalog())
    with Session(fresh_demo_engine) as session:
        session.execute(text("SET TRANSACTION READ ONLY"))
        verify_seed_state(session)
    with Session(fresh_demo_engine) as session:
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


def test_clean_demo_never_repairs_an_unseeded_database(fresh_demo_engine: Engine) -> None:
    with Session(fresh_demo_engine) as session:
        session.execute(text("SET TRANSACTION READ ONLY"))
        with pytest.raises(ValueError, match="Incomplete demo"):
            verify_seed_state(session)
