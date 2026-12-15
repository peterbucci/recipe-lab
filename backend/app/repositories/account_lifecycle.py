import hashlib
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import delete, exists, select, text, update
from sqlalchemy.orm import Session

from app.models import (
    CATALOG_REQUEST_PENDING,
    AbuseRateLimitBucket,
    CatalogCurator,
    CommunityModerator,
    IngredientCatalogAuditEvent,
    IngredientCatalogRequest,
    OIDCIdentity,
    PreferenceEvent,
    Recipe,
    RecipeDraft,
    RecipeDraftCategory,
    RecipeDraftIngredient,
    RecipeDraftInstruction,
    RecipeDraftInstructionAction,
    RecipeDraftInstructionActionInput,
    RecipeDraftInstructionActionMeasure,
    RecipeDuplicateCandidate,
    RecipeDuplicateDecision,
    RecipeDuplicatePreflight,
    RecipeModerationAuditEvent,
    RecipeRating,
    RecipeReport,
    RecipeSave,
    RecipeVersionPublication,
    RecommendationDismissal,
    RecommendationExposure,
    RecommendationSettings,
    User,
    UserFollow,
    UserSession,
)
from app.models.recommendation_pilot import EXPOSURE_RETENTION
from app.schemas.recommendation_export import (
    EXPORT_PAGE_SIZE,
    DismissalExport,
    ExposureExport,
    RecommendationExport,
)

DELETED_REPORT_FINGERPRINT = hashlib.sha256(b"deleted-account-report").hexdigest()
DELETED_MODERATION_FINGERPRINT = hashlib.sha256(b"deleted-account-moderation-action").hexdigest()
_ACCOUNT_DELETION_LEDGER_LOCK_KEY = "account-deletion-ledger-v1"


def lock_account_deletion_ledger_writer(session: Session) -> None:
    """Let normal deletions proceed together while excluding a ledger snapshot."""

    session.execute(
        text(
            "SELECT pg_advisory_xact_lock_shared(hashtextextended(:ledger_key, CAST(0 AS bigint)))"
        ),
        {"ledger_key": _ACCOUNT_DELETION_LEDGER_LOCK_KEY},
    )


def lock_account_deletion_ledger_exclusive(session: Session) -> None:
    """Freeze account deletion while exporting or replaying one complete ledger."""

    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:ledger_key, CAST(0 AS bigint)))"),
        {"ledger_key": _ACCOUNT_DELETION_LEDGER_LOCK_KEY},
    )


def get_account_user_for_update(session: Session, user_id: UUID) -> User | None:
    return session.scalar(select(User).where(User.id == user_id).with_for_update())


def lock_account_lifecycle_user(session: Session, user_id: UUID) -> None:
    """Serialize destructive lifecycle work before taking individual row locks."""

    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:account_key, CAST(0 AS bigint)))"),
        {"account_key": f"account-lifecycle\x1f{user_id}"},
    )


def list_oidc_identity_keys_for_user(
    session: Session,
    user_id: UUID,
) -> list[tuple[str, str]]:
    statement = (
        select(OIDCIdentity.issuer, OIDCIdentity.subject)
        .where(OIDCIdentity.user_id == user_id)
        .order_by(OIDCIdentity.issuer, OIDCIdentity.subject)
    )
    return [(issuer, subject) for issuer, subject in session.execute(statement)]


def list_user_sessions_for_update(session: Session, user_id: UUID) -> list[UserSession]:
    """Lock every member session in stable order before locking the user row."""

    statement = (
        select(UserSession)
        .where(UserSession.user_id == user_id)
        .order_by(UserSession.id)
        .with_for_update()
    )
    return list(session.scalars(statement))


def export_recommendation_data(
    session: Session, user_id: UUID, *, page: int = 1
) -> RecommendationExport:
    """Export only the locked actor's current choices and unexpired display history."""

    offset = (page - 1) * EXPORT_PAGE_SIZE
    settings = session.get(RecommendationSettings, user_id)
    exposures = session.scalars(
        select(RecommendationExposure)
        .where(
            RecommendationExposure.user_id == user_id,
            RecommendationExposure.displayed_at > datetime.now(UTC) - EXPOSURE_RETENTION,
        )
        .order_by(RecommendationExposure.displayed_at, RecommendationExposure.id)
        .offset(offset)
        .limit(EXPORT_PAGE_SIZE + 1)
    ).all()
    dismissals = session.scalars(
        select(RecommendationDismissal)
        .where(
            RecommendationDismissal.user_id == user_id,
            RecommendationDismissal.restored_at.is_(None),
        )
        .order_by(RecommendationDismissal.recipe_id)
        .offset(offset)
        .limit(EXPORT_PAGE_SIZE + 1)
    ).all()
    return RecommendationExport(
        personalized=settings.personalized if settings else False,
        track_displays=settings.track_displays if settings else False,
        contribute=settings.contribute if settings else False,
        contribution_since=settings.contribution_since if settings else None,
        updated_at=settings.updated_at if settings else None,
        exposures=[
            ExposureExport.model_validate(row, from_attributes=True)
            for row in exposures[:EXPORT_PAGE_SIZE]
        ],
        dismissals=[
            DismissalExport.model_validate(row, from_attributes=True)
            for row in dismissals[:EXPORT_PAGE_SIZE]
        ],
        page=page,
        has_more=len(exposures) > EXPORT_PAGE_SIZE or len(dismissals) > EXPORT_PAGE_SIZE,
    )


def purge_member_private_data(
    session: Session,
    *,
    user_id: UUID,
    deleted_at: datetime,
) -> None:
    """Erase private account state while retaining publication and catalog audit topology."""

    draft_ids = select(RecipeDraft.id).where(RecipeDraft.author_user_id == user_id)
    action_ids = select(RecipeDraftInstructionAction.id).where(
        RecipeDraftInstructionAction.recipe_draft_id.in_(draft_ids)
    )
    execution_options = {"synchronize_session": False}
    # Stable attribution and edition history remain public, but a tombstoned
    # account no longer has authority to publish another edition.
    session.execute(
        update(Recipe)
        .where(Recipe.owner_user_id == user_id)
        .values(owner_user_id=None)
        .execution_options(**execution_options)
    )
    session.execute(
        delete(RecipeDraftCategory)
        .where(RecipeDraftCategory.recipe_draft_id.in_(draft_ids))
        .execution_options(**execution_options)
    )
    session.execute(
        delete(RecipeDraftInstructionActionMeasure)
        .where(
            RecipeDraftInstructionActionMeasure.recipe_draft_instruction_action_id.in_(action_ids)
        )
        .execution_options(**execution_options)
    )
    session.execute(
        delete(RecipeDraftInstructionActionInput)
        .where(RecipeDraftInstructionActionInput.recipe_draft_id.in_(draft_ids))
        .execution_options(**execution_options)
    )
    session.execute(
        delete(RecipeDraftInstructionAction)
        .where(RecipeDraftInstructionAction.recipe_draft_id.in_(draft_ids))
        .execution_options(**execution_options)
    )
    session.execute(
        delete(RecipeDraftInstruction)
        .where(RecipeDraftInstruction.recipe_draft_id.in_(draft_ids))
        .execution_options(**execution_options)
    )
    session.execute(
        delete(RecipeDraftIngredient)
        .where(RecipeDraftIngredient.recipe_draft_id.in_(draft_ids))
        .execution_options(**execution_options)
    )
    session.execute(
        delete(RecipeDraft)
        .where(
            RecipeDraft.author_user_id == user_id,
            RecipeDraft.status.in_(("active", "discarded")),
        )
        .execution_options(**execution_options)
    )
    session.execute(
        update(RecipeDraft)
        .where(
            RecipeDraft.author_user_id == user_id,
            RecipeDraft.status == "published",
        )
        .values(
            title="",
            description=None,
            servings=None,
            total_time_minutes=None,
            active_time_minutes=None,
            difficulty=None,
            notes=None,
            updated_at=deleted_at,
        )
        .execution_options(**execution_options)
    )

    private_preflight_ids = select(RecipeDuplicatePreflight.id).where(
        RecipeDuplicatePreflight.actor_user_id == user_id,
        ~exists().where(
            RecipeVersionPublication.duplicate_preflight_id == RecipeDuplicatePreflight.id
        ),
    )
    session.execute(
        delete(RecipeDuplicateDecision)
        .where(RecipeDuplicateDecision.preflight_id.in_(private_preflight_ids))
        .execution_options(**execution_options)
    )
    session.execute(
        delete(RecipeDuplicateCandidate)
        .where(RecipeDuplicateCandidate.preflight_id.in_(private_preflight_ids))
        .execution_options(**execution_options)
    )
    session.execute(
        delete(RecipeDuplicatePreflight)
        .where(RecipeDuplicatePreflight.id.in_(private_preflight_ids))
        .execution_options(**execution_options)
    )

    pending_request_ids = select(IngredientCatalogRequest.id).where(
        IngredientCatalogRequest.requester_user_id == user_id,
        IngredientCatalogRequest.status == CATALOG_REQUEST_PENDING,
    )
    session.execute(
        delete(IngredientCatalogAuditEvent)
        .where(IngredientCatalogAuditEvent.request_id.in_(pending_request_ids))
        .execution_options(**execution_options)
    )
    session.execute(
        delete(IngredientCatalogRequest)
        .where(IngredientCatalogRequest.id.in_(pending_request_ids))
        .execution_options(**execution_options)
    )
    terminal_request_ids = select(IngredientCatalogRequest.id).where(
        IngredientCatalogRequest.requester_user_id == user_id,
        IngredientCatalogRequest.status != CATALOG_REQUEST_PENDING,
    )
    session.execute(
        update(IngredientCatalogAuditEvent)
        .where(
            IngredientCatalogAuditEvent.request_id.in_(terminal_request_ids),
            IngredientCatalogAuditEvent.event_type == "submitted",
        )
        .values(payload=IngredientCatalogAuditEvent.payload.op("-")("context"))
        .execution_options(**execution_options)
    )
    session.execute(
        update(IngredientCatalogRequest)
        .where(IngredientCatalogRequest.id.in_(terminal_request_ids))
        .values(context=None)
        .execution_options(**execution_options)
    )

    for model in (
        RecipeSave,
        RecipeRating,
        PreferenceEvent,
        RecommendationExposure,
        RecommendationDismissal,
        RecommendationSettings,
    ):
        session.execute(
            delete(model).where(model.user_id == user_id).execution_options(**execution_options)
        )
    session.execute(
        delete(UserFollow)
        .where((UserFollow.follower_user_id == user_id) | (UserFollow.followed_user_id == user_id))
        .execution_options(**execution_options)
    )
    session.execute(
        update(RecipeReport)
        .where(RecipeReport.reporter_user_id == user_id)
        .values(details=None, request_fingerprint=DELETED_REPORT_FINGERPRINT)
        .execution_options(**execution_options)
    )
    session.execute(
        update(RecipeModerationAuditEvent)
        .where(RecipeModerationAuditEvent.actor_user_id == user_id)
        .values(
            private_note=None,
            request_fingerprint=DELETED_MODERATION_FINGERPRINT,
        )
        .execution_options(**execution_options)
    )
    session.execute(
        delete(AbuseRateLimitBucket)
        .where(AbuseRateLimitBucket.account_user_id == user_id)
        .execution_options(**execution_options)
    )
    session.execute(
        delete(CommunityModerator)
        .where(CommunityModerator.user_id == user_id)
        .execution_options(**execution_options)
    )
    session.execute(
        delete(CatalogCurator)
        .where(CatalogCurator.user_id == user_id)
        .execution_options(**execution_options)
    )
    session.execute(
        delete(OIDCIdentity)
        .where(OIDCIdentity.user_id == user_id)
        .execution_options(**execution_options)
    )
    session.execute(
        delete(UserSession)
        .where(UserSession.user_id == user_id)
        .execution_options(**execution_options)
    )
