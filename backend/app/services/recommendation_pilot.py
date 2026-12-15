"""Local pilot only. The caller holds the active member lock through commit."""

import base64
import hashlib
import hmac
from datetime import datetime
from secrets import token_hex
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import MemberRecommendationStrategy, ResearchSettings
from app.core.domain_errors import (
    DomainConflictError,
    DomainForbiddenError,
    DomainPreconditionFailedError,
)
from app.homepage_content import FEATURED_RECIPE_IDS
from app.models import (
    RecipeEdition,
    RecommendationDismissal,
    RecommendationExposure,
    RecommendationSettings,
)
from app.models.recommendation_pilot import RECEIPT_TTL
from app.repositories.recipes import list_public_current_recipe_versions_in_order
from app.repositories.recommendation_pilot import (
    displayed_position,
    hidden_recipes,
    remove_hidden_recipe,
)
from app.repositories.recommendations import current_public_recommendation_ids
from app.schemas.recommendations import (
    MEMBER_RECOMMENDATION_LIMIT,
    HiddenRecommendation,
    RecommendationChoices,
    RecommendationDisplay,
    RecommendationFeedback,
    RecommendationSettingsResponse,
)
from app.services.auth import utc_now

type Strategy = MemberRecommendationStrategy | Literal["featured-v1"]


class PilotDisabled(DomainForbiddenError):
    code = "recommendation_pilot_disabled"
    public_message = "These recommendation controls are unavailable."


class InvalidDisplay(DomainConflictError):
    code = "invalid_recommendation_display"
    public_message = "Refresh the recommendations and try again."


class StaleSettings(DomainPreconditionFailedError):
    code = "stale_recommendation_settings"
    public_message = "Reload the page to check your current settings."


def _revision(session_id: UUID, member: RecommendationSettings | None) -> str:
    # A different sign-in or a consent change invalidates forms in older tabs.
    key = bytes.fromhex(member.receipt_key) if member else b""
    return hashlib.sha256(session_id.bytes + key).hexdigest()


def require_current_settings(
    session: Session, actor: UUID, session_id: UUID, if_match: str | None
) -> RecommendationSettings | None:
    """Bind changes and every export page to the session that read the choices."""
    member = session.get(RecommendationSettings, actor)
    if if_match != f'"{_revision(session_id, member)}"':
        raise StaleSettings
    return member


class _Receipt(BaseModel):
    id: UUID
    strategy: Strategy
    artifact_version: Strategy
    policy: Literal["local-v1"] = "local-v1"
    versions: tuple[UUID, ...] = Field(min_length=1, max_length=MEMBER_RECOMMENDATION_LIMIT)
    issued_at: datetime
    allow_display: bool


def _signature(member: RecommendationSettings, payload: bytes) -> bytes:
    # Bind the actor without putting account identifiers in a browser token.
    return (
        hmac.digest(bytes.fromhex(member.receipt_key), member.user_id.bytes + payload, "sha256")
        .hex()
        .encode("ascii")
    )


def _tracking_enabled(member: RecommendationSettings, settings: ResearchSettings) -> bool:
    return (
        member.personalized and member.track_displays and settings.recommendation_collection_enabled
    )


def _strategy_enabled(strategy: Strategy, settings: ResearchSettings) -> bool:
    # The baseline remains a valid fallback while the content experiment is enabled.
    return settings.member_recommendations_enabled and (
        strategy in ("baseline-v1", "featured-v1")
        or strategy == settings.member_recommendation_strategy
    )


def issue_receipt(
    member: RecommendationSettings,
    settings: ResearchSettings,
    strategy: Strategy,
    versions: tuple[UUID, ...],
) -> str | None:
    """A signed suggestion authorizes explicit feedback without recording a display."""
    allow_display = _tracking_enabled(member, settings)
    if (
        not member.personalized
        or not versions
        or not _strategy_enabled(strategy, settings)
        or (strategy == "featured-v1" and not allow_display)
    ):
        return None
    # Each deterministic strategy is its own artifact, including after a fallback.
    receipt = _Receipt(
        id=uuid4(),
        strategy=strategy,
        artifact_version=strategy,
        versions=versions,
        issued_at=utc_now(),
        allow_display=allow_display,
    )
    payload = base64.urlsafe_b64encode(receipt.model_dump_json().encode())
    return (payload + b"." + _signature(member, payload)).decode("ascii")


def _verify(member: RecommendationSettings, display: RecommendationDisplay) -> _Receipt:
    payload, _, signature = display.receipt.encode().partition(b".")
    if not hmac.compare_digest(signature, _signature(member, payload)):
        raise InvalidDisplay
    try:
        receipt = _Receipt.model_validate_json(base64.urlsafe_b64decode(payload))
    except ValueError as exc:
        raise InvalidDisplay from exc
    if (
        receipt.issued_at + RECEIPT_TTL <= utc_now()
        or receipt.artifact_version != receipt.strategy
        or display.position >= len(receipt.versions)
        or receipt.versions[display.position] != display.recipe_version_id
    ):
        raise InvalidDisplay
    return receipt


def personal_settings(
    session: Session, actor: UUID, settings: ResearchSettings
) -> RecommendationSettings | None:
    if not settings.member_recommendations_enabled:
        return None
    member = session.get(RecommendationSettings, actor)
    return member if member and member.personalized else None


def read_or_update_settings(
    session: Session,
    actor: UUID,
    settings: ResearchSettings,
    session_id: UUID,
    choices: RecommendationChoices | None = None,
    if_match: str | None = None,
) -> RecommendationSettingsResponse:
    if not settings.member_recommendations_enabled:
        raise PilotDisabled
    if choices is None:
        member = session.get(RecommendationSettings, actor)
    else:
        member = require_current_settings(session, actor, session_id, if_match)
        if member is None:
            member = RecommendationSettings(
                user_id=actor, personalized=False, track_displays=False, contribute=False
            )
            session.add(member)
        track = choices.personalized and choices.track_displays
        if track and not member.track_displays and not settings.recommendation_collection_enabled:
            raise PilotDisabled
        if (
            member.contribute != choices.contribute
            or member.personalized != choices.personalized
            or member.track_displays != track
        ):
            if member.contribute != choices.contribute:
                member.contribution_since = utc_now() if choices.contribute else None
            member.personalized = choices.personalized
            member.track_displays = track
            member.contribute = choices.contribute
            # Revocation persists across toggling a choice off and back on.
            member.receipt_key = token_hex(32)
        session.flush()

    featured: tuple[UUID, ...] = ()
    receipt = None
    if member and _tracking_enabled(member, settings):
        featured = tuple(
            recipe.id
            for recipe in list_public_current_recipe_versions_in_order(session, FEATURED_RECIPE_IDS)
        )
        receipt = issue_receipt(member, settings, "featured-v1", featured)
    return RecommendationSettingsResponse(
        revision=_revision(session_id, member),
        personalized=member.personalized if member else False,
        contribute=member.contribute if member else False,
        track_displays=member.track_displays if member else False,
        collection_enabled=settings.recommendation_collection_enabled,
        hidden=[
            HiddenRecommendation(recipe_id=recipe_id, title=title)
            for recipe_id, title in hidden_recipes(session, actor)
        ],
        featured_receipt=receipt,
        featured_version_ids=list(featured),
    )


def _verified_suggestion(
    session: Session,
    member: RecommendationSettings,
    settings: ResearchSettings,
    display: RecommendationDisplay,
) -> _Receipt:
    receipt = _verify(member, display)
    if not _strategy_enabled(receipt.strategy, settings):
        raise PilotDisabled
    version = display.recipe_version_id
    if version not in current_public_recommendation_ids(session, (version,)):
        raise InvalidDisplay
    return receipt


def record_display(
    session: Session, actor: UUID, settings: ResearchSettings, display: RecommendationDisplay
) -> None:
    member = personal_settings(session, actor, settings)
    if member is None or not _tracking_enabled(member, settings):
        raise PilotDisabled
    receipt = _verified_suggestion(session, member, settings, display)
    if not receipt.allow_display:
        raise InvalidDisplay
    if displayed_position(session, actor, receipt.id, display.position) is None:
        session.add(
            RecommendationExposure(
                user_id=actor,
                receipt_id=receipt.id,
                position=display.position,
                recipe_version_id=display.recipe_version_id,
                strategy=receipt.strategy,
                artifact_version=receipt.artifact_version,
                policy=receipt.policy,
                contribute=member.contribute,
                displayed_at=utc_now(),
            )
        )


def record_dismissal(
    session: Session, actor: UUID, settings: ResearchSettings, feedback: RecommendationFeedback
) -> None:
    member = personal_settings(session, actor, settings)
    if member is None:
        raise PilotDisabled
    receipt = _verified_suggestion(session, member, settings, feedback)
    if receipt.strategy == "featured-v1":
        raise InvalidDisplay
    version = feedback.recipe_version_id
    stable_id = session.scalar(
        select(RecipeEdition.recipe_id).where(RecipeEdition.recipe_version_id == version)
    )
    if stable_id is None:
        raise InvalidDisplay
    dismissal = session.get(RecommendationDismissal, (actor, stable_id), with_for_update=True)
    if dismissal is None:
        dismissal = RecommendationDismissal(user_id=actor, recipe_id=stable_id)
        session.add(dismissal)
    elif dismissal.restored_at is None:
        if dismissal.recipe_version_id != version or dismissal.reason != feedback.reason:
            raise InvalidDisplay
        return
    elif receipt.issued_at <= dismissal.restored_at:
        # A delayed click from any pre-Undo tab cannot hide the recipe again.
        raise InvalidDisplay
    dismissal.recipe_version_id = version
    dismissal.reason = feedback.reason
    dismissal.dismissed_at = utc_now()
    dismissal.restored_at = None


def undo_dismissal(
    session: Session, actor: UUID, recipe_id: UUID, session_id: UUID, if_match: str | None
) -> None:
    require_current_settings(session, actor, session_id, if_match)
    remove_hidden_recipe(session, actor, recipe_id, utc_now())
