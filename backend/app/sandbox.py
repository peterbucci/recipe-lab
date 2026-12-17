"""Private initialization/verification command; never erases product records."""

import argparse
import sys
from datetime import UTC, datetime

from sqlalchemy import text

from app.core.config import settings
from app.db.session import SessionLocal
from app.repositories.sandbox import database_name
from app.seeds.sandbox import verify_seed_state
from app.services.sandbox import initialize_generation_workflow, verify_active_generation


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("initialize", "verify", "verify-clean"))
    parser.add_argument("--expected-database-name", required=True)
    arguments = parser.parse_args(argv)
    try:
        with SessionLocal() as session:
            if arguments.command == "initialize":
                initialize_generation_workflow(
                    session,
                    settings=settings,
                    expected_database_name=arguments.expected_database_name,
                    now=datetime.now(UTC),
                )
            else:
                session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
                if database_name(session) != arguments.expected_database_name:
                    raise ValueError("Database mismatch.")
                verify_active_generation(session, settings=settings, now=datetime.now(UTC))
                if arguments.command == "verify-clean":
                    verify_seed_state(session)
    except Exception:  # noqa: BLE001
        print("Sandbox generation operation failed.", file=sys.stderr)
        return 1
    print("Sandbox generation verified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
