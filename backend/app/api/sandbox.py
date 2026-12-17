from collections.abc import Iterator

from fastapi import Response
from sqlalchemy import event
from sqlalchemy.orm import Session

from app.api.dependencies import SessionDependency, SettingsDependency
from app.services.auth import utc_now
from app.services.sandbox import require_generation_window, verify_active_generation


def require_active_sandbox(
    settings: SettingsDependency,
    response: Response,
    session: SessionDependency,
) -> Iterator[None]:
    if not settings.sandbox.enabled:
        yield
        return

    response.headers["Cache-Control"] = "no-store"

    def verify_binding(current: Session) -> None:
        verify_active_generation(current, settings=settings, now=utc_now())
        # A pool checkout or the generation lookup itself can block.
        require_generation_window(settings, now=utc_now())

    # Finish the independent admission read before the request needs a connection.
    # The route and abuse limiter still own their separate transaction boundaries.
    with Session(bind=session.get_bind()) as admission:
        verify_binding(admission)

    def guard_commit(pending: Session) -> None:
        if pending.in_nested_transaction():
            return
        # A request admitted just before reset can wait on a lock. Flush before
        # the final check so those writes are still reversible when time runs out.
        pending.flush()
        verify_binding(pending)

    event.listen(session, "before_commit", guard_commit)
    try:
        yield
    finally:
        event.remove(session, "before_commit", guard_commit)
