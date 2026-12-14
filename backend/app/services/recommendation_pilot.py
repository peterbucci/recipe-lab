"""Local pilot only. The caller holds the active member lock through commit."""

import base64
import hashlib
import hmac
from datetime import timedelta
from secrets import token_hex
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import ResearchSettings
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
from app.services.recommendation_scoring import BASELINE_STRATEGY

RECEIPT_TTL = timedelta(minutes=15)
type Strategy = Literal["baseline-v1", "featured-v1"]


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
    expires: int


def _signature(member: RecommendationSettings, payload: bytes) -> bytes:
    # Bind the actor without putting account identifiers in a browser token.
    return (
        hmac.digest(bytes.fromhex(member.receipt_key), member.user_id.bytes + payload, "sha256")
        .hex()
        .encode("ascii")
    )


def issue_receipt(
    member: RecommendationSettings,
    settings: ResearchSettings,
    strategy: Strategy,
    versions: tuple[UUID, ...],
) -> str | None:
    """Signing is stateless. The first qualifying acknowledgement creates the row."""
    if not member.personalized or not settings.recommendation_collection_enabled or not versions:
        return None
    # These two deterministic strategies have no separate trained artifact.
    receipt = _Receipt(
        id=uuid4(),
        strategy=strategy,
        artifact_version=strategy,
        versions=versions,
        expires=int((utc_now() + RECEIPT_TTL).timestamp()),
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
        receipt.expires <= utc_now().timestamp()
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
            member = RecommendationSettings(user_id=actor, personalized=False, contribute=False)
            session.add(member)
        if member.contribute != choices.contribute or member.personalized != choices.personalized:
            if member.contribute != choices.contribute:
                member.contribution_since = utc_now() if choices.contribute else None
            member.personalized = choices.personalized
            member.contribute = choices.contribute
            # Revocation persists across toggling a choice off and back on.
            member.receipt_key = token_hex(32)
        session.flush()

    featured: tuple[UUID, ...] = ()
    receipt = None
    if member and member.personalized and settings.recommendation_collection_enabled:
        featured = tuple(
            recipe.id
            for recipe in list_public_current_recipe_versions_in_order(session, FEATURED_RECIPE_IDS)
        )
        receipt = issue_receipt(member, settings, "featured-v1", featured)
    return RecommendationSettingsResponse(
        revision=_revision(session_id, member),
        personalized=member.personalized if member else False,
        contribute=member.contribute if member else False,
        collection_enabled=settings.recommendation_collection_enabled,
        hidden=[
            HiddenRecommendation(recipe_id=recipe_id, title=title)
            for recipe_id, title in hidden_recipes(session, actor)
        ],
        featured_receipt=receipt,
        featured_version_ids=list(featured),
    )


def record_display_or_feedback(
    session: Session,
    actor: UUID,
    settings: ResearchSettings,
    display: RecommendationDisplay,
) -> None:
    member = personal_settings(session, actor, settings)
    if not settings.recommendation_collection_enabled or member is None:
        raise PilotDisabled
    receipt = _verify(member, display)
    version = display.recipe_version_id
    if version not in current_public_recommendation_ids(session, (version,)):
        raise InvalidDisplay
    exposure = displayed_position(session, actor, receipt.id, display.position)
    if isinstance(display, RecommendationFeedback):
        if (
            receipt.strategy != BASELINE_STRATEGY
            or exposure is None
            or exposure.recipe_version_id != version
            or exposure.undone_at is not None
        ):
            raise InvalidDisplay
        stable_id = session.scalar(
            select(RecipeEdition.recipe_id).where(RecipeEdition.recipe_version_id == version)
        )
        if stable_id is None:
            raise InvalidDisplay
        previous = session.get(RecommendationDismissal, (actor, stable_id))
        if previous is not None:
            if previous.recipe_version_id != version or previous.reason != display.reason:
                raise InvalidDisplay
            return
        session.add(
            RecommendationDismissal(
                user_id=actor,
                recipe_id=stable_id,
                recipe_version_id=version,
                reason=display.reason,
                dismissed_at=utc_now(),
            )
        )
    elif exposure is None:
        session.add(
            RecommendationExposure(
                user_id=actor,
                receipt_id=receipt.id,
                position=display.position,
                recipe_version_id=version,
                strategy=receipt.strategy,
                artifact_version=receipt.artifact_version,
                policy=receipt.policy,
                contribute=member.contribute,
                displayed_at=utc_now(),
            )
        )


def undo_dismissal(
    session: Session, actor: UUID, recipe_id: UUID, session_id: UUID, if_match: str | None
) -> None:
    require_current_settings(session, actor, session_id, if_match)
    remove_hidden_recipe(session, actor, recipe_id, utc_now())
