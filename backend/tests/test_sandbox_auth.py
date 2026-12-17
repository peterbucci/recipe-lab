from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from secrets import token_urlsafe
from uuid import UUID, uuid4

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, func, select
from sqlalchemy.orm import Session

import app.api.abuse as abuse_api
import app.api.sandbox as sandbox_admission
from app.api.routes import recipe_drafts
from app.core.config import Settings, get_settings
from app.core.security import (
    AUTH_CSRF_COOKIE_NAME,
    AUTH_FORCE_LOGIN_COOKIE_NAME,
    AUTH_SESSION_COOKIE_NAME,
    token_digest,
)
from app.models import AbuseRateLimitBucket, OIDCIdentity, RecipeDraft, User, UserSession
from app.models.auth import SandboxVisitorEntry
from app.models.sandbox import SandboxGeneration
from app.schemas.recipe_drafts import RecipeDraftDetailResponse
from app.services.auth import (
    DemoCapacityReachedError,
    DemoEntryExpiredError,
    DemoGenerationChangedError,
    DemoUnavailableError,
    issue_sandbox_session,
    resolve_authenticated_session,
    revoke_authenticated_session,
)
from app.services.recipe_drafts import recipe_draft_detail_response
from tests.application import application_with_database
from tests.conftest import isolated_postgres_engine, make_alembic_config


def sandbox_settings(now: datetime, **overrides: object) -> Settings:
    return Settings.model_validate(
        {
            "app_environment": "test",
            "database_url": "postgresql+psycopg://test:test@localhost/recipe_lab_sandbox_auth_test",
            "auth_allowed_origins": "https://app.example.test",
            "sandbox_enabled": True,
            "sandbox_generation_id": uuid4(),
            "sandbox_started_at": now - timedelta(minutes=1),
            "sandbox_expires_at": now + timedelta(hours=1),
            "sandbox_contact_url": "https://portfolio.example.test/contact",
            "oidc_issuer": "",
            "oidc_client_id": "",
            "oidc_redirect_uri": "",
            "oidc_client_secret": None,
            **overrides,
        }
    )


def test_guest_entry_has_separate_identity_digest_only_storage_and_truthful_assurance(
    db_session: Session,
) -> None:
    now = datetime.now(UTC)
    settings = sandbox_settings(now)
    generation = settings.sandbox.generation_id
    assert generation is not None
    key = token_urlsafe(32)
    first = issue_sandbox_session(
        db_session, settings=settings, entry_key=key, generation_id=generation, now=now
    )
    retry = issue_sandbox_session(
        db_session, settings=settings, entry_key=key, generation_id=generation, now=now
    )
    second = issue_sandbox_session(
        db_session,
        settings=settings,
        entry_key=token_urlsafe(32),
        generation_id=generation,
        now=now,
    )
    assert first.user.id == retry.user.id
    assert first.session_token == retry.session_token
    assert first.csrf_token == retry.csrf_token
    assert first.user.id != second.user.id
    assert first.user.account_kind == "member"
    assert first.user.handle is not None
    assert first.user.email is not None and first.user.email.endswith(".invalid")
    assert first.expires_at == settings.sandbox.expires_at
    assert db_session.scalar(select(func.count()).select_from(OIDCIdentity)) == 0
    stored = db_session.scalar(select(UserSession).where(UserSession.user_id == first.user.id))
    assert stored is not None
    assert stored.authenticated_at is None
    assert stored.token_digest == token_digest(first.session_token)
    assert stored.csrf_token_digest == token_digest(first.csrf_token)
    entry = db_session.get(SandboxVisitorEntry, token_digest(key))
    assert entry is not None and entry.entry_digest != key
    authenticated = resolve_authenticated_session(
        db_session, settings=settings, raw_session_token=first.session_token, now=now
    )
    assert authenticated is not None and authenticated.temporary
    assert authenticated.authenticated_at is None


def test_guest_retry_never_resurrects_revoked_session(db_session: Session) -> None:
    now = datetime.now(UTC)
    settings = sandbox_settings(now)
    generation = settings.sandbox.generation_id
    assert generation is not None
    key = token_urlsafe(32)
    issued = issue_sandbox_session(
        db_session, settings=settings, entry_key=key, generation_id=generation, now=now
    )
    authenticated = resolve_authenticated_session(
        db_session, settings=settings, raw_session_token=issued.session_token, now=now
    )
    assert authenticated is not None
    revoke_authenticated_session(db_session, authenticated=authenticated, now=now)
    with pytest.raises(DemoEntryExpiredError):
        issue_sandbox_session(
            db_session, settings=settings, entry_key=key, generation_id=generation, now=now
        )


def test_guest_session_expires_when_mode_or_generation_changes(db_session: Session) -> None:
    now = datetime.now(UTC)
    settings = sandbox_settings(now)
    generation = settings.sandbox.generation_id
    assert generation is not None
    issued = issue_sandbox_session(
        db_session,
        settings=settings,
        entry_key=token_urlsafe(32),
        generation_id=generation,
        now=now,
    )
    disabled = settings.model_copy(update={"sandbox_enabled": False})
    replacement = settings.model_copy(update={"sandbox_generation_id": uuid4()})
    for invalid_settings, invalid_time in (
        (disabled, now),
        (replacement, now),
        (settings, now + timedelta(hours=1)),
    ):
        assert (
            resolve_authenticated_session(
                db_session,
                settings=invalid_settings,
                raw_session_token=issued.session_token,
                now=invalid_time,
            )
            is None
        )
    with pytest.raises(DemoUnavailableError):
        issue_sandbox_session(
            db_session,
            settings=disabled,
            entry_key=token_urlsafe(32),
            generation_id=generation,
            now=now,
        )
    with pytest.raises(DemoGenerationChangedError):
        issue_sandbox_session(
            db_session,
            settings=replacement,
            entry_key=token_urlsafe(32),
            generation_id=generation,
            now=now,
        )


@dataclass(frozen=True)
class SandboxApi:
    client: TestClient
    engine: Engine
    settings: Settings


@contextmanager
def _fresh_generation(postgres_url: str) -> Iterator[tuple[Engine, Settings]]:
    with isolated_postgres_engine(postgres_url) as engine:
        config = make_alembic_config()
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
        settings = sandbox_settings(datetime.now(UTC))
        with Session(engine) as session, session.begin():
            session.add(
                SandboxGeneration(
                    generation_id=settings.sandbox.generation_id,
                    started_at=settings.sandbox.started_at,
                    expires_at=settings.sandbox.expires_at,
                )
            )
        yield engine, settings


@pytest.fixture(scope="module")
def sandbox_database(postgres_url: str) -> Iterator[tuple[Engine, Settings]]:
    with _fresh_generation(postgres_url) as database:
        yield database


@contextmanager
def _sandbox_client(engine: Engine, settings: Settings) -> Iterator[TestClient]:
    with application_with_database(engine, expire_on_commit=False) as application:
        application.dependency_overrides[get_settings] = lambda: settings
        with TestClient(application, base_url="https://app.example.test") as client:
            yield client


@pytest.fixture
def sandbox_api(sandbox_database: tuple[Engine, Settings]) -> Iterator[SandboxApi]:
    engine, original_settings = sandbox_database
    settings = original_settings.model_copy()
    with Session(engine) as session, session.begin():
        session.execute(delete(AbuseRateLimitBucket))
        session.execute(delete(RecipeDraft))
        session.execute(delete(UserSession))
        session.execute(delete(User))
    with _sandbox_client(engine, settings) as client:
        yield SandboxApi(client, engine, settings)


def entry_payload(settings: Settings, entry_key: str | None = None) -> dict[str, str]:
    return {
        "entry_key": entry_key or token_urlsafe(32),
        "generation_id": str(settings.sandbox.generation_id),
    }


def test_entry_status_and_cookies_no_staff_and_no_active_identity_replacement(
    sandbox_api: SandboxApi,
) -> None:
    client = sandbox_api.client
    anonymous = client.get("/api/auth/session")
    assert anonymous.json() == {"status": "anonymous", "demo_available": True}
    assert anonymous.headers["cache-control"] == "no-store"
    status = client.get("/api/auth/demo")
    assert status.status_code == 200
    assert status.json()["generation_id"] == str(sandbox_api.settings.sandbox.generation_id)
    assert status.headers["cache-control"] == "no-store"
    headers = {"Origin": "https://app.example.test"}
    first = client.post("/api/auth/demo", json=entry_payload(sandbox_api.settings), headers=headers)
    assert first.status_code == 200
    assert first.json()["status"] == "authenticated"
    assert first.json()["temporary"] is True
    assert first.json()["expires_at"] is not None
    assert first.json()["capabilities"] == {
        "review_ingredient_requests": False,
        "moderate_recipe_reports": False,
    }
    for path, code in (
        ("/api/ingredient-requests", "catalog_curator_required"),
        ("/api/moderation/recipe-reports", "recipe_moderator_required"),
    ):
        denied = client.get(path)
        assert denied.status_code == 403
        assert denied.json()["error"]["code"] == code
    assert first.headers["cache-control"] == "no-store"
    cookies = first.headers.get_list("set-cookie")
    assert any("HttpOnly" in cookie and "Secure" in cookie for cookie in cookies)
    assert all("SameSite=lax" in cookie for cookie in cookies)
    original_cookie = client.cookies.get(AUTH_SESSION_COOKIE_NAME)
    second = client.post(
        "/api/auth/demo", json=entry_payload(sandbox_api.settings), headers=headers
    )
    assert second.status_code == 200
    assert second.json()["user"]["id"] == first.json()["user"]["id"]
    assert "set-cookie" not in second.headers
    assert client.cookies.get(AUTH_SESSION_COOKIE_NAME) == original_cookie
    restored = client.get("/api/auth/session").json()
    assert "demo_available" not in restored
    assert restored["user"] == first.json()["user"]
    assert restored["temporary"] is True
    assert datetime.fromisoformat(restored["expires_at"]) == datetime.fromisoformat(
        first.json()["expires_at"]
    )
    with Session(sandbox_api.engine) as session:
        assert session.scalar(select(func.count()).select_from(User)) == 1
        assert session.scalar(select(func.count()).select_from(OIDCIdentity)) == 0


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Origin": "https://other.example.test"},
        {"Origin": "https://app.example.test", "Sec-Fetch-Site": "cross-site"},
    ],
)
def test_anonymous_entry_rejects_missing_or_cross_origin_evidence(
    sandbox_api: SandboxApi,
    headers: dict[str, str],
) -> None:
    response = sandbox_api.client.post(
        "/api/auth/demo",
        json=entry_payload(sandbox_api.settings),
        headers=headers,
    )
    assert response.status_code == 403
    with Session(sandbox_api.engine) as session:
        assert session.scalar(select(func.count()).select_from(User)) == 0


def test_guest_sensitive_operations_remain_truthful_and_logout_prevents_retry(
    sandbox_api: SandboxApi,
) -> None:
    client = sandbox_api.client
    payload = entry_payload(sandbox_api.settings)
    headers = {"Origin": "https://app.example.test"}
    entered = client.post("/api/auth/demo", json=payload, headers=headers)
    assert entered.status_code == 200
    assert client.get("/api/auth/reauthenticate").status_code == 403
    csrf = client.cookies.get(AUTH_CSRF_COOKIE_NAME)
    assert csrf is not None
    mutation_headers = {**headers, "X-CSRF-Token": csrf}
    deletion = client.request(
        "DELETE",
        "/api/auth/account",
        headers=mutation_headers,
        json={"confirmation": entered.json()["user"]["handle"]},
    )
    assert deletion.status_code == 403
    assert deletion.json()["error"]["code"] == "demo_sensitive_operation_unavailable"
    assert client.post("/api/auth/logout", headers=headers).status_code == 403
    assert client.post("/api/auth/logout", headers=mutation_headers).status_code == 204
    assert client.cookies.get(AUTH_FORCE_LOGIN_COOKIE_NAME) is None
    assert client.get("/api/auth/session").json() == {"status": "anonymous", "demo_available": True}
    replay = client.post("/api/auth/demo", json=payload, headers=headers)
    assert replay.status_code == 409
    assert replay.json()["error"]["code"] == "demo_entry_expired"
    with Session(sandbox_api.engine) as session:
        assert session.scalar(select(func.count()).select_from(User)) == 1


def test_fresh_demo_rejects_previous_visitors_csrf_and_revoked_cookie(
    sandbox_api: SandboxApi,
) -> None:
    client = sandbox_api.client
    origin = {"Origin": "https://app.example.test"}
    first = client.post("/api/auth/demo", json=entry_payload(sandbox_api.settings), headers=origin)
    assert first.status_code == 200
    old_session = client.cookies.get(AUTH_SESSION_COOKIE_NAME)
    old_csrf = client.cookies.get(AUTH_CSRF_COOKIE_NAME)
    assert old_session and old_csrf
    old_headers = {**origin, "X-CSRF-Token": old_csrf}
    assert client.post("/api/auth/logout", headers=old_headers).status_code == 204

    fresh = client.post("/api/auth/demo", json=entry_payload(sandbox_api.settings), headers=origin)
    assert fresh.status_code == 200
    visitor = fresh.json()["user"]
    assert visitor["id"] != first.json()["user"]["id"]
    assert client.cookies.get(AUTH_SESSION_COOKIE_NAME) != old_session
    assert client.cookies.get(AUTH_CSRF_COOKIE_NAME) != old_csrf

    delayed = client.patch(
        "/api/auth/session/profile",
        headers=old_headers,
        json={"handle": visitor["handle"], "display_name": "Delayed edit"},
    )
    assert delayed.status_code == 403
    assert delayed.json()["error"]["code"] == "invalid_csrf"
    assert client.get("/api/auth/session").json()["user"] == visitor
    replay = client.get(
        "/api/auth/session", headers={"Cookie": f"{AUTH_SESSION_COOKIE_NAME}={old_session}"}
    )
    assert replay.json() == {"status": "anonymous", "demo_available": True}


@pytest.mark.parametrize("damage", ["missing_binding", "extended_lifetime"])
def test_incomplete_or_extended_visitor_sessions_cannot_authorize_writes(
    sandbox_api: SandboxApi, damage: str
) -> None:
    client = sandbox_api.client
    headers = {"Origin": "https://app.example.test"}
    entered = client.post(
        "/api/auth/demo", json=entry_payload(sandbox_api.settings), headers=headers
    )
    assert entered.status_code == 200
    csrf = client.cookies.get(AUTH_CSRF_COOKIE_NAME)
    assert csrf
    with Session(sandbox_api.engine) as session, session.begin():
        if damage == "missing_binding":
            session.execute(delete(SandboxVisitorEntry))
        else:
            stored = session.scalars(select(UserSession)).one()
            stored.expires_at += timedelta(hours=1)

    rejected = client.post(
        "/api/recipe-drafts",
        headers={**headers, "X-CSRF-Token": csrf, "Idempotency-Key": str(uuid4())},
        json={"draft_kind": "original", "source_version_id": None},
    )
    assert rejected.status_code == 401
    assert client.get("/api/auth/session").json() == {"status": "anonymous", "demo_available": True}
    with Session(sandbox_api.engine) as session:
        assert session.scalar(select(func.count()).select_from(RecipeDraft)) == 0


def test_expiry_after_draft_flush_rolls_back_only_the_pending_write(
    sandbox_api: SandboxApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = sandbox_api.client
    headers = {"Origin": "https://app.example.test"}
    entered = client.post(
        "/api/auth/demo", json=entry_payload(sandbox_api.settings), headers=headers
    )
    assert entered.status_code == 200
    csrf = client.cookies.get(AUTH_CSRF_COOKIE_NAME)
    assert csrf
    with Session(sandbox_api.engine) as session:
        buckets_before = session.scalar(select(func.count()).select_from(AbuseRateLimitBucket))

    deadline = sandbox_api.settings.sandbox.expires_at
    assert deadline is not None

    def expire_after_flush(draft: RecipeDraft) -> RecipeDraftDetailResponse:
        result = recipe_draft_detail_response(draft)
        monkeypatch.setattr(sandbox_admission, "utc_now", lambda: deadline)
        return result

    monkeypatch.setattr(recipe_drafts, "recipe_draft_detail_response", expire_after_flush)
    response = client.post(
        "/api/recipe-drafts",
        headers={**headers, "X-CSRF-Token": csrf, "Idempotency-Key": str(uuid4())},
        json={"draft_kind": "original", "source_version_id": None},
    )
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "sandbox_unavailable"
    assert response.headers["Cache-Control"] == "no-store"
    assert "Location" not in response.headers
    with Session(sandbox_api.engine) as session:
        assert session.scalar(select(func.count()).select_from(RecipeDraft)) == 0
        buckets_after = session.scalar(select(func.count()).select_from(AbuseRateLimitBucket))
        assert buckets_after is not None and buckets_before is not None
        assert buckets_after > buckets_before


def test_new_identity_does_not_bypass_network_entry_limits(
    sandbox_api: SandboxApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Only the limiter's clock moves. The real session and generation remain active.
    now = datetime.now(UTC).replace(second=20, microsecond=0)
    monkeypatch.setattr(abuse_api, "utc_now", lambda: now)
    sandbox_api.settings.abuse_rate_limit_window_seconds = 60
    sandbox_api.settings.abuse_rate_limit_auth_network = 1
    headers = {"Origin": "https://app.example.test"}
    first = sandbox_api.client.post(
        "/api/auth/demo",
        json=entry_payload(sandbox_api.settings),
        headers=headers,
    )
    assert first.status_code == 200
    sandbox_api.client.cookies.clear()
    limited = sandbox_api.client.post(
        "/api/auth/demo",
        json=entry_payload(sandbox_api.settings),
        headers=headers,
    )
    assert limited.status_code == 429
    assert limited.json()["error"]["code"] == "rate_limit_exceeded"
    assert limited.headers["Retry-After"] == "40"
    assert "set-cookie" not in limited.headers
    with Session(sandbox_api.engine) as session:
        assert session.scalar(select(func.count()).select_from(User)) == 1
    now += timedelta(seconds=40)
    recovered = sandbox_api.client.post(
        "/api/auth/demo", json=entry_payload(sandbox_api.settings), headers=headers
    )
    assert recovered.status_code == 200
    assert recovered.json()["user"]["id"] != first.json()["user"]["id"]


def test_visitor_and_network_draft_limits_recover_at_the_minute_boundary(
    sandbox_api: SandboxApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, settings = sandbox_api.client, sandbox_api.settings
    settings.abuse_rate_limit_window_seconds = 60
    settings.abuse_rate_limit_fork_account = 1
    settings.abuse_rate_limit_fork_network = 3
    now = datetime.now(UTC).replace(second=15, microsecond=0)
    monkeypatch.setattr(abuse_api, "utc_now", lambda: now)
    origin = {"Origin": "https://app.example.test"}

    def enter() -> None:
        client.cookies.clear()
        client.post(
            "/api/auth/demo", json=entry_payload(settings), headers=origin
        ).raise_for_status()

    def create_draft(expected_status: int) -> None:
        csrf = client.cookies.get(AUTH_CSRF_COOKIE_NAME)
        assert csrf
        response = client.post(
            "/api/recipe-drafts",
            headers={**origin, "X-CSRF-Token": csrf, "Idempotency-Key": str(uuid4())},
            json={"draft_kind": "original", "source_version_id": None},
        )
        assert response.status_code == expected_status
        if expected_status == 429:
            assert response.json()["error"]["code"] == "rate_limit_exceeded"
            assert response.headers["Retry-After"] == "45"

    enter()
    create_draft(201)
    create_draft(429)  # Only the first visitor has reached a limit.
    enter()
    create_draft(201)
    enter()
    create_draft(429)  # A fresh account still shares all three network attempts.
    assert client.get("/api/recipe-drafts").json()["items"] == []
    now += timedelta(seconds=45)
    create_draft(201)
    with Session(sandbox_api.engine) as session:
        assert session.scalar(select(func.count()).select_from(RecipeDraft)) == 3


def test_generation_capacity_survives_sign_out_and_recovers_on_fresh_schema(
    sandbox_api: SandboxApi, postgres_url: str
) -> None:
    client, settings = sandbox_api.client, sandbox_api.settings
    settings.sandbox_entry_global_limit = 1
    origin = {"Origin": "https://app.example.test"}
    payload = entry_payload(settings)
    first = client.post("/api/auth/demo", json=payload, headers=origin)
    assert first.status_code == 200
    # Simulate a lost response. A retry at capacity must reissue the original
    # cookies from committed data without extending the visit or allocating a slot.
    original_session = client.cookies.get(AUTH_SESSION_COOKIE_NAME)
    original_csrf = client.cookies.get(AUTH_CSRF_COOKIE_NAME)
    assert original_session and original_csrf
    client.cookies.clear()
    retry = client.post("/api/auth/demo", json=payload, headers=origin)
    assert retry.status_code == 200
    assert retry.json()["user"]["id"] == first.json()["user"]["id"]
    assert client.cookies.get(AUTH_SESSION_COOKIE_NAME) == original_session
    assert datetime.fromisoformat(retry.json()["expires_at"]) == datetime.fromisoformat(
        first.json()["expires_at"]
    )
    assert client.cookies.get(AUTH_CSRF_COOKIE_NAME) == original_csrf
    logout = client.post("/api/auth/logout", headers={**origin, "X-CSRF-Token": original_csrf})
    assert logout.status_code == 204
    full = client.post("/api/auth/demo", json=entry_payload(settings), headers=origin)
    assert full.status_code == 429
    assert full.json()["error"]["code"] == "demo_capacity_reached"
    assert 0 < int(full.headers["Retry-After"]) <= 3600
    assert "set-cookie" not in full.headers
    with Session(sandbox_api.engine) as session:
        assert session.scalar(select(func.count()).select_from(SandboxVisitorEntry)) == 1

    with _fresh_generation(postgres_url) as (engine, replacement):
        replacement.sandbox_entry_global_limit = 1
        # An equivalent non-UTC representation must work even on a UTC database host.
        deadline = replacement.sandbox_expires_at
        assert deadline
        replacement.sandbox_expires_at = deadline.astimezone(timezone(timedelta(hours=-5)))
        with _sandbox_client(engine, replacement) as fresh:
            stale = fresh.post("/api/auth/demo", json=payload, headers=origin)
            assert stale.status_code == 409
            assert stale.json()["error"]["code"] == "demo_generation_changed"
            new = fresh.post("/api/auth/demo", json=entry_payload(replacement), headers=origin)
            assert new.status_code == 200
            assert new.json()["user"]["id"] != first.json()["user"]["id"]
            assert datetime.fromisoformat(new.json()["expires_at"]) == deadline


def test_demo_cannot_enable_tracking_or_export_even_with_local_pilot_flags(
    sandbox_api: SandboxApi,
) -> None:
    client, settings = sandbox_api.client, sandbox_api.settings
    settings.app_environment = "local"
    settings.member_recommendations_enabled = True
    settings.recommendation_collection_enabled = True
    origin = {"Origin": "https://app.example.test"}
    client.post("/api/auth/demo", json=entry_payload(settings), headers=origin).raise_for_status()
    csrf = client.cookies.get(AUTH_CSRF_COOKIE_NAME)
    assert csrf
    headers = {**origin, "X-CSRF-Token": csrf}
    path = "/api/my/recommendations"
    shelf = client.get(path).json()
    assert shelf["mode"] == "disabled" and shelf["items"] == [] and shelf["receipt"] is None
    suggestion = {"receipt": "synthetic", "position": 0, "recipe_version_id": str(uuid4())}
    for denied in (
        client.get(f"{path}/settings"),
        client.get(f"{path}/export"),
        client.put(
            f"{path}/settings",
            headers=headers,
            json={"personalized": True, "track_displays": True, "contribute": True},
        ),
        client.post(f"{path}/displays", headers=headers, json=suggestion),
        client.post(f"{path}/dismissals", headers=headers, json=suggestion),
    ):
        assert denied.status_code == 403
        assert denied.json()["error"]["code"] == "recommendation_pilot_disabled"


def test_disabled_demo_hides_configuration_and_cannot_issue_a_session(
    sandbox_api: SandboxApi,
) -> None:
    disabled = sandbox_api.settings.model_copy(update={"sandbox_enabled": False})
    with application_with_database(sandbox_api.engine) as application:
        application.dependency_overrides[get_settings] = lambda: disabled
        with TestClient(application, base_url="https://app.example.test") as client:
            assert client.get("/api/auth/session").json() == {"status": "anonymous"}
            response = client.get("/api/auth/demo")
            assert response.status_code == 200
            assert response.json() == {
                "enabled": False,
                "generation_id": None,
                "expires_at": None,
                "contact_url": None,
            }
            denied = client.post(
                "/api/auth/demo",
                json=entry_payload(disabled),
                headers={"Origin": "https://app.example.test"},
            )
            assert denied.status_code == 404
    with Session(sandbox_api.engine) as session:
        assert session.scalar(select(func.count()).select_from(User)) == 0


def test_entry_rejects_previous_generation_before_any_identity_is_created(
    sandbox_api: SandboxApi,
) -> None:
    payload = {**entry_payload(sandbox_api.settings), "generation_id": str(uuid4())}
    response = sandbox_api.client.post(
        "/api/auth/demo",
        json=payload,
        headers={"Origin": "https://app.example.test"},
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "demo_generation_changed"
    with Session(sandbox_api.engine) as session:
        assert session.scalar(select(func.count()).select_from(User)) == 0


def test_concurrent_entries_coalesce_retries_and_enforce_generation_capacity(
    sandbox_api: SandboxApi,
) -> None:
    settings = sandbox_api.settings
    settings.sandbox_entry_global_limit = 2
    generation = settings.sandbox.generation_id
    assert generation is not None
    key = token_urlsafe(32)

    def enter(entry_key: str) -> UUID | None:
        with Session(sandbox_api.engine) as session, session.begin():
            try:
                return issue_sandbox_session(
                    session,
                    settings=settings,
                    entry_key=entry_key,
                    generation_id=generation,
                    now=datetime.now(UTC),
                ).user.id
            except DemoCapacityReachedError:
                return None

    with ThreadPoolExecutor(max_workers=4) as pool:
        same = list(pool.map(enter, [key] * 4))
        others = list(pool.map(enter, [token_urlsafe(32) for _ in range(4)]))
    assert same[0] is not None and len(set(same)) == 1
    assert sum(value is not None for value in others) == 1
    with Session(sandbox_api.engine) as session:
        assert session.scalar(select(func.count()).select_from(User)) == 2
        assert session.scalar(select(func.count()).select_from(SandboxVisitorEntry)) == 2
