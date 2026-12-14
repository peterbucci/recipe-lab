"""Private local recommendation controls and estimated displays."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, Response

from app.api.cache import apply_private_no_store, private_no_store_headers
from app.api.dependencies import (
    CsrfProtectedUntouchedSessionDependency,
    RequiredUntouchedAuthenticatedSessionDependency,
    SessionDependency,
    SettingsDependency,
)
from app.api.member_context import lock_active_member_actor
from app.repositories.account_lifecycle import export_recommendation_data
from app.schemas.errors import ErrorResponse
from app.schemas.recommendation_export import RecommendationExport
from app.schemas.recommendations import (
    RecommendationChoices,
    RecommendationDisplay,
    RecommendationFeedback,
    RecommendationSettingsResponse,
)
from app.services.recommendation_pilot import (
    PilotDisabled,
    read_or_update_settings,
    record_display_or_feedback,
    require_current_settings,
    undo_dismissal,
)

router = APIRouter(
    prefix="/my/recommendations",
    responses={
        401: {"model": ErrorResponse, "description": "A valid member session is required."},
        403: {"model": ErrorResponse, "description": "Pilot unavailable or request not allowed."},
        422: {"model": ErrorResponse, "description": "Invalid pilot request."},
    },
)
SETTINGS_ERRORS: dict[int | str, dict[str, object]] = {
    412: {"model": ErrorResponse, "description": "The session or settings revision changed."},
}
SettingsRevision = Annotated[
    str | None,
    Header(alias="If-Match", description="Quoted revision from the latest settings response."),
]
DISPLAY_ERRORS: dict[int | str, dict[str, object]] = {
    409: {"model": ErrorResponse, "description": "Invalid, stale or unacknowledged display."},
}


@router.get("/settings")
def get_recommendation_settings(
    response: Response,
    session: SessionDependency,
    authenticated: RequiredUntouchedAuthenticatedSessionDependency,
    settings: SettingsDependency,
) -> RecommendationSettingsResponse:
    apply_private_no_store(response)
    actor = lock_active_member_actor(session, authenticated)
    result = read_or_update_settings(session, actor, settings.research, authenticated.session_id)
    session.commit()
    return result


@router.put("/settings", responses=SETTINGS_ERRORS)
def update_recommendation_settings(
    choices: RecommendationChoices,
    response: Response,
    session: SessionDependency,
    authenticated: CsrfProtectedUntouchedSessionDependency,
    settings: SettingsDependency,
    if_match: SettingsRevision = None,
) -> RecommendationSettingsResponse:
    apply_private_no_store(response)
    actor = lock_active_member_actor(session, authenticated)
    result = read_or_update_settings(
        session, actor, settings.research, authenticated.session_id, choices, if_match
    )
    session.commit()
    return result


@router.post("/displays", status_code=204, responses=DISPLAY_ERRORS)
def acknowledge_display(
    display: RecommendationDisplay,
    session: SessionDependency,
    authenticated: CsrfProtectedUntouchedSessionDependency,
    settings: SettingsDependency,
) -> Response:
    actor = lock_active_member_actor(session, authenticated)
    record_display_or_feedback(session, actor, settings.research, display)
    session.commit()
    return Response(status_code=204, headers=private_no_store_headers())


@router.post("/dismissals", status_code=204, responses=DISPLAY_ERRORS)
def dismiss_recommendation(
    feedback: RecommendationFeedback,
    session: SessionDependency,
    authenticated: CsrfProtectedUntouchedSessionDependency,
    settings: SettingsDependency,
) -> Response:
    actor = lock_active_member_actor(session, authenticated)
    record_display_or_feedback(session, actor, settings.research, feedback)
    session.commit()
    return Response(status_code=204, headers=private_no_store_headers())


@router.delete("/dismissals/{recipe_id}", status_code=204, responses=SETTINGS_ERRORS)
def remove_dismissal(
    recipe_id: UUID,
    session: SessionDependency,
    authenticated: CsrfProtectedUntouchedSessionDependency,
    settings: SettingsDependency,
    if_match: SettingsRevision = None,
) -> Response:
    actor = lock_active_member_actor(session, authenticated)
    if not settings.research.member_recommendations_enabled:
        raise PilotDisabled
    undo_dismissal(session, actor, recipe_id, authenticated.session_id, if_match)
    session.commit()
    return Response(status_code=204, headers=private_no_store_headers())


@router.get("/export", responses=SETTINGS_ERRORS)
def export_recommendations(
    response: Response,
    session: SessionDependency,
    authenticated: RequiredUntouchedAuthenticatedSessionDependency,
    settings: SettingsDependency,
    page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
    if_match: SettingsRevision = None,
) -> RecommendationExport:
    apply_private_no_store(response)
    actor = lock_active_member_actor(session, authenticated)
    if not settings.research.member_recommendations_enabled:
        raise PilotDisabled
    require_current_settings(session, actor, authenticated.session_id, if_match)
    result = export_recommendation_data(session, actor, page=page)
    session.commit()
    return result
