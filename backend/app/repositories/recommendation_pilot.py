"""Member-scoped pilot queries, retention and aggregate operator reporting."""

from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import and_, delete, distinct, func, select, tuple_, update
from sqlalchemy.orm import Session

from app.core.config import MemberRecommendationStrategy
from app.models import (
    ACCOUNT_KIND_MEMBER,
    USER_STATUS_ACTIVE,
    PreferenceEvent,
    Recipe,
    RecipeEdition,
    RecipeVersion,
    RecommendationDismissal,
    RecommendationExposure,
    RecommendationSettings,
    User,
)
from app.models.recommendation_pilot import EXPOSURE_RETENTION, RECEIPT_TTL
from app.policies.recipe_visibility import publicly_readable_recipe_version_filter

ATTRIBUTION_WINDOW = timedelta(minutes=15)


def hidden_recipes(session: Session, actor: UUID) -> list[tuple[UUID, str | None]]:
    # The dismissal survives withdrawal. Do not expose a private title on this path.
    query = (
        select(RecommendationDismissal.recipe_id, RecipeVersion.title)
        .join(Recipe, Recipe.id == RecommendationDismissal.recipe_id)
        .outerjoin(
            RecipeVersion,
            and_(
                RecipeVersion.id == Recipe.current_recipe_version_id,
                publicly_readable_recipe_version_filter(),
            ),
        )
        .where(
            RecommendationDismissal.user_id == actor, RecommendationDismissal.restored_at.is_(None)
        )
        .order_by(RecommendationDismissal.dismissed_at.desc(), RecommendationDismissal.recipe_id)
    )
    return [(recipe_id, title) for recipe_id, title in session.execute(query)]


def displayed_position(
    session: Session, actor: UUID, receipt_id: UUID, position: int
) -> RecommendationExposure | None:
    return session.scalar(
        select(RecommendationExposure).where(
            RecommendationExposure.user_id == actor,
            RecommendationExposure.receipt_id == receipt_id,
            RecommendationExposure.position == position,
        )
    )


def remove_hidden_recipe(session: Session, actor: UUID, recipe_id: UUID, now: datetime) -> None:
    dismissal = session.get(RecommendationDismissal, (actor, recipe_id))
    if dismissal is None or dismissal.restored_at is not None:
        return
    # Retain the replay cutoff until all earlier receipts expire, even without analytics.
    dismissal.restored_at = now
    dismissal.reason = None
    session.execute(
        update(RecommendationExposure)
        .where(
            RecommendationExposure.user_id == actor,
            RecommendationExposure.undone_at.is_(None),
            RecommendationExposure.strategy.in_(("baseline-v1", "content-v2")),
            RecommendationExposure.recipe_version_id.in_(
                select(RecipeEdition.recipe_version_id).where(RecipeEdition.recipe_id == recipe_id)
            ),
        )
        .values(undone_at=now)
        .execution_options(synchronize_session=False)
    )


def purge_expired_exposures(session: Session, now: datetime) -> int:
    ids = (
        select(RecommendationExposure.id)
        .where(RecommendationExposure.displayed_at <= now - EXPOSURE_RETENTION)
        .order_by(RecommendationExposure.displayed_at, RecommendationExposure.id)
        .limit(1000)
        .with_for_update(skip_locked=True)
    )
    removed = session.scalars(
        delete(RecommendationExposure)
        .where(RecommendationExposure.id.in_(ids))
        .returning(RecommendationExposure.id)
        .execution_options(synchronize_session=False)
    )
    return len(removed.all())


def purge_restored_dismissals(session: Session, now: datetime) -> int:
    row = RecommendationDismissal
    expired = (
        select(row.user_id, row.recipe_id)
        .where(row.restored_at <= now - RECEIPT_TTL)
        .order_by(row.restored_at, row.user_id, row.recipe_id)
        .limit(1000)
        .with_for_update(skip_locked=True)
    )
    removed = session.scalars(
        delete(row)
        .where(tuple_(row.user_id, row.recipe_id).in_(expired))
        .returning(row.recipe_id)
        .execution_options(synchronize_session=False)
    )
    return len(removed.all())


def experiment_report(
    session: Session,
    now: datetime,
    *,
    active_strategy: MemberRecommendationStrategy = "baseline-v1",
) -> dict[str, dict[str, int]]:
    """Aggregate acknowledged positions and subsequent actions in a single snapshot."""
    strategies = ("baseline-v1", "featured-v1", "content-v2")
    report = {
        strategy: dict(displays=0, views=0, saves=0, high_ratings=0, forks=0)
        for strategy in strategies
        if strategy != "content-v2" or strategy == active_strategy
    }
    exposure = RecommendationExposure
    choices = RecommendationSettings
    displays = (
        select(
            exposure.id,
            exposure.strategy,
            exposure.displayed_at,
            exposure.user_id,
            exposure.recipe_version_id,
        )
        .join(choices, choices.user_id == exposure.user_id)
        .join(User, User.id == exposure.user_id)
        .where(
            User.account_kind == ACCOUNT_KIND_MEMBER,
            User.status == USER_STATUS_ACTIVE,
            choices.personalized,
            choices.track_displays,
            choices.contribute,
            exposure.contribute,
            # A rollback must not reassign an action to an earlier baseline display.
            exposure.strategy.in_(strategies),
            exposure.displayed_at >= choices.updated_at,
            exposure.displayed_at >= choices.contribution_since,
            exposure.displayed_at > now - EXPOSURE_RETENTION,
            exposure.displayed_at <= now,
        )
        .cte("displays")
    )
    # PostgreSQL DISTINCT ON assigns each action to one position across all strategies.
    # The immutable position ID breaks ties when two receipts were acknowledged together.
    event = PreferenceEvent
    position = displays.c
    actions = (
        select(position.id, event.event_type, event.saved_value, event.rating_value)
        .join(
            event,
            and_(
                event.user_id == position.user_id,
                event.recipe_version_id == position.recipe_version_id,
                event.occurred_at >= position.displayed_at,
                event.occurred_at < position.displayed_at + ATTRIBUTION_WINDOW,
                event.occurred_at <= now,
            ),
        )
        .distinct(event.id)
        .order_by(event.id, position.displayed_at.desc(), position.id.desc())
        .subquery()
    )
    action = actions.c
    count = func.count(distinct(position.id))
    query = (
        select(
            position.strategy,
            count,
            count.filter(action.event_type == "view"),
            count.filter(action.event_type == "save", action.saved_value),
            count.filter(action.event_type == "rating", action.rating_value >= 4),
            count.filter(action.event_type == "fork"),
        )
        .outerjoin(actions, action.id == position.id)
        .group_by(position.strategy)
    )
    for strategy, total, views, saves, ratings, forks in session.execute(query):
        report[strategy] = dict(
            displays=total, views=views, saves=saves, high_ratings=ratings, forks=forks
        )
    return report
