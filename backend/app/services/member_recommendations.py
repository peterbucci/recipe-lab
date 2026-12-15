"""Route the local member shelf without changing the research preview."""

import logging
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.config import MemberRecommendationStrategy
from app.models import RecipeVersion
from app.repositories.content_recommendations import load_content_data
from app.repositories.recommendations import current_public_recommendation_cards
from app.services.content_scoring import (
    CONTENT_STRATEGY,
    SERVING_POLICY,
    ContentReasonCode,
    score_content,
)
from app.services.recommendations import BASELINE_STRATEGY, recommend_recipe_versions

_logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class MemberPick:
    recipe: RecipeVersion
    reason_code: ContentReasonCode


@dataclass(frozen=True, slots=True)
class MemberShelf:
    strategy: MemberRecommendationStrategy
    items: tuple[MemberPick, ...]


def _content_shelf(session: Session, actor: UUID, limit: int) -> MemberShelf:
    data = load_content_data(session, actor, SERVING_POLICY)
    picks = score_content(
        data.candidates,
        data.history,
        limit,
        policy=SERVING_POLICY,
        personal_only=True,
        staple_ingredient_ids=data.staple_ingredient_ids,
    )
    cards = current_public_recommendation_cards(
        session, tuple(pick.recipe_version_id for pick in picks)
    )
    return MemberShelf(
        CONTENT_STRATEGY,
        tuple(
            MemberPick(cards[pick.recipe_version_id], pick.reason_code)
            for pick in picks
            if pick.recipe_version_id in cards and pick.reason_code is not None
        ),
    )


def member_shelf(
    session: Session, actor: UUID, limit: int, strategy: MemberRecommendationStrategy
) -> MemberShelf:
    if strategy == CONTENT_STRATEGY:
        try:
            # A valid empty ranking stays empty so negative feedback and family
            # limits cannot be bypassed by silently filling from a different model.
            return _content_shelf(session, actor, limit)
        except (ValueError, ArithmeticError):
            # Do not log the member, recipe data or the failing input.
            _logger.warning("Content scoring unavailable. Using the recommendation baseline.")

    result = recommend_recipe_versions(session, actor, limit, personal_only=True)
    return MemberShelf(
        BASELINE_STRATEGY,
        tuple(
            MemberPick(item.recipe, item.reason_code)
            for item in result.items
            if item.reason_code is not None
        ),
    )
