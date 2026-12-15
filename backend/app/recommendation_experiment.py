"""Local recommendation experiment reporting and exposure retention."""

import argparse
import json
import sys
from collections.abc import Sequence
from datetime import datetime

from sqlalchemy.exc import SQLAlchemyError

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.repositories.recommendation_pilot import (
    experiment_report,
    purge_expired_exposures,
    purge_restored_dismissals,
)
from app.services.auth import utc_now


def _purge(now: datetime) -> int:
    total = 0
    while True:
        with SessionLocal.begin() as session:
            removed = purge_expired_exposures(session, now)
            removed += purge_restored_dismissals(session, now)
        if not removed:
            return total
        total += removed


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser(
        "purge", help="Remove expired displays and Undo markers even when the pilot is off."
    )
    commands.add_parser("report", help="Compare aggregate actions for local pilot strategies.")
    args = parser.parse_args(argv)
    try:
        if args.command == "purge":
            print(json.dumps({"purged": _purge(utc_now())}))
        elif get_settings().research.recommendation_collection_enabled:
            with SessionLocal() as session:
                report = experiment_report(session, utc_now())
            print(json.dumps(report, sort_keys=True))
        else:
            print("Reporting requires local recommendation collection.", file=sys.stderr)
            return 1
    except SQLAlchemyError:
        # Never emit database details or bound parameters from private records.
        print("Recommendation experiment command failed.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
