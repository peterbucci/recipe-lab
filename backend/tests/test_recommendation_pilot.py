"""The local pilot records qualified, receipt-bound displays, never response counts."""

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from threading import Barrier
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, select
from sqlalchemy.orm import Session

from app.api.dependencies import SessionDependency, get_optional_untouched_authenticated_session
from app.core.config import Settings, get_settings
from app.core.security import generate_opaque_token, token_digest
from app.models import (
    PreferenceEvent,
    RecommendationDismissal,
    RecommendationExposure,
    RecommendationSettings,
    User,
    UserSession,
)
from app.repositories.recommendation_pilot import purge_expired_exposures, purge_restored_dismissals
from app.seeds.identifiers import seed_uuid
from app.services import recommendation_pilot
from app.services.account_lifecycle import tombstone_member_from_durable_deletion_evidence
from app.services.auth import AuthenticatedSession, resolve_authenticated_session
from tests.application import application_with_database
from tests.member_session import MemberCredentials, authenticate_client, create_member_credentials
from tests.recommendation_support import SETTINGS, set_recommendation_choices, settings_headers

SHELF = "/api/my/recommendations"
DISPLAYS = f"{SHELF}/displays"
DISMISSALS = f"{SHELF}/dismissals"
PREVIEW = "/api/recommendations"
SAVED = seed_uuid("recipe-lab-demo-v1", "recipe-version", "carrot-walnut-snack-cake-v1")
OPT_IN = {"personalized": True, "contribute": False}


@dataclass
class Pilot:
    engine: Engine
    client: TestClient
    alice: MemberCredentials
    bob: MemberCredentials
    settings: Settings

    def exposures(self) -> list[RecommendationExposure]:
        with Session(self.engine) as session:
            return list(
                session.scalars(
                    select(RecommendationExposure).where(
                        RecommendationExposure.user_id.in_([self.alice.user_id, self.bob.user_id])
                    )
                )
            )


@pytest.fixture
def pilot(seeded_api_engine: Engine) -> Iterator[Pilot]:
    engine = seeded_api_engine
    alice = create_member_credentials(engine, user_id=uuid4(), handle="pilot_alice")
    bob = create_member_credentials(engine, user_id=uuid4(), handle="pilot_bob")
    settings = Settings(
        app_environment="local",
        member_recommendations_enabled=True,
        recommendation_collection_enabled=True,
    )
    try:
        with application_with_database(engine) as app, TestClient(app) as client:
            app.dependency_overrides[get_settings] = lambda: settings
            authenticate_client(client, alice)
            client.put(
                f"/api/recipes/{SAVED}/save", headers={"Idempotency-Key": str(uuid4())}
            ).raise_for_status()
            yield Pilot(engine, client, alice, bob, settings)
    finally:
        with Session(engine) as session, session.begin():
            session.execute(delete(User).where(User.id.in_([alice.user_id, bob.user_id])))


def _display(ranking: dict[str, Any], position: int = 0) -> dict[str, Any]:
    assert ranking["mode"] == "for_you" and ranking["receipt"]
    return {
        "receipt": ranking["receipt"],
        "position": position,
        "recipe_version_id": ranking["items"][position]["recipe"]["id"],
    }


def _enroll(client: TestClient) -> dict[str, Any]:
    set_recommendation_choices(client, track_displays=True)
    return _display(client.get(SHELF).json())


def test_preview_and_shelf_respect_independent_choices_and_rollback(pilot: Pilot) -> None:
    client = pilot.client
    initial = client.get(SETTINGS)
    assert initial.headers["cache-control"] == "private, no-store"
    assert "Cookie" in initial.headers["vary"]
    assert initial.json() == {
        "revision": client.get(SETTINGS).json()["revision"],
        "personalized": False,
        "contribute": False,
        "track_displays": False,
        "collection_enabled": True,
        "hidden": [],
        "featured_receipt": None,
        "featured_version_ids": [],
    }
    assert client.get(SHELF).json()["mode"] == "disabled"
    assert not client.get(PREVIEW).json()["personalized"]

    for personalized, contribute in [(False, True), (True, False), (True, True), (False, False)]:
        updated = set_recommendation_choices(
            client, personalized=personalized, contribute=contribute
        )
        assert updated.json()["revision"] == client.get(SETTINGS).json()["revision"]
        assert updated.headers["cache-control"] == "private, no-store"
        assert updated.json()["personalized"] is personalized
        assert updated.json()["contribute"] is contribute
        assert client.get(PREVIEW).json()["personalized"] is personalized
        assert not updated.json()["track_displays"]
        assert updated.json()["featured_receipt"] is None
        assert updated.json()["featured_version_ids"] == []
        ranking = client.get(SHELF).json()
        assert ranking["mode"] == ("for_you" if personalized else "disabled")
        assert bool(ranking["receipt"]) is personalized
    assert not pilot.exposures()

    display = _enroll(client)
    pilot.settings.recommendation_collection_enabled = False
    assert client.post(DISPLAYS, json=display).status_code == 403
    ranking = client.get(SHELF).json()
    assert ranking["mode"] == "for_you" and ranking["receipt"]
    assert client.get(SETTINGS).json()["featured_receipt"] is None
    assert client.get(PREVIEW).json()["personalized"]
    headers = settings_headers(client)
    pilot.settings.member_recommendations_enabled = False
    assert client.get(SHELF).json()["mode"] == "disabled"
    assert not client.get(PREVIEW).json()["personalized"]
    assert client.put(SETTINGS, json=OPT_IN, headers=headers).status_code == 403
    assert client.get(SETTINGS).status_code == 403
    assert client.post(DISMISSALS, json=_display(ranking)).status_code == 403
    assert not pilot.exposures()


def test_tracking_requires_explicit_current_consent_and_an_enabled_operator(pilot: Pilot) -> None:
    client = pilot.client
    # An older client that only opts into personalization cannot enroll in tracking.
    legacy = client.put(SETTINGS, json=OPT_IN, headers=settings_headers(client)).raise_for_status()
    assert not legacy.json()["track_displays"]
    assert client.post(DISPLAYS, json=_display(client.get(SHELF).json())).status_code == 403
    assert (
        client.put(
            SETTINGS, json={**OPT_IN, "track_displays": 1}, headers=settings_headers(client)
        ).status_code
        == 422
    )

    stale = settings_headers(client)
    display = _enroll(client)
    assert client.get(SETTINGS).json()["track_displays"]
    assert client.put(SETTINGS, json=OPT_IN, headers=stale).status_code == 412
    pilot.settings.recommendation_collection_enabled = False
    assert client.post(DISPLAYS, json=display).status_code == 403
    revoked = set_recommendation_choices(client).json()
    assert not revoked["track_displays"] and revoked["personalized"]
    assert (
        client.put(
            SETTINGS, json={**OPT_IN, "track_displays": True}, headers=settings_headers(client)
        ).status_code
        == 403
    )
    pilot.settings.recommendation_collection_enabled = True
    assert client.post(DISPLAYS, json=display).status_code == 403
    _enroll(client)
    assert client.post(DISPLAYS, json=display).status_code == 409
    assert client.post(DISMISSALS, json=display).status_code == 409

    # A stale checkbox cannot preserve tracking after personalization is turned off.
    off = set_recommendation_choices(
        client, personalized=False, contribute=True, track_displays=True
    ).json()
    assert off["contribute"] and not off["personalized"] and not off["track_displays"]
    assert not client.get(SETTINGS).json()["track_displays"]
    assert not pilot.exposures()


def test_operator_restart_cannot_reclassify_a_feedback_only_receipt(pilot: Pilot) -> None:
    client = pilot.client
    set_recommendation_choices(client, track_displays=True)
    pilot.settings.recommendation_collection_enabled = False
    feedback_only = _display(client.get(SHELF).json())
    assert client.post(DISPLAYS, json=feedback_only).status_code == 403

    pilot.settings.recommendation_collection_enabled = True
    assert client.get(SETTINGS).json()["track_displays"]
    assert client.post(DISPLAYS, json=feedback_only).status_code == 409
    assert client.post(DISMISSALS, json=feedback_only).status_code == 204
    assert not pilot.exposures()


def test_content_receipts_keep_the_actual_strategy_on_export_undo_and_rollback(
    pilot: Pilot,
) -> None:
    client = pilot.client
    baseline = _enroll(client)
    version = UUID(baseline["recipe_version_id"])
    with Session(pilot.engine) as session:
        member = session.get(RecommendationSettings, pilot.alice.user_id)
        assert member
        sign = recommendation_pilot.issue_receipt
        assert sign(member, pilot.settings.research, "content-v2", (version,)) is None
        pilot.settings.member_recommendation_strategy = "content-v2"
        fallback = sign(member, pilot.settings.research, "baseline-v1", (version,))
        content = sign(member, pilot.settings.research, "content-v2", (version,))
        pending = sign(member, pilot.settings.research, "content-v2", (version,))
        assert fallback and content and pending

    for receipt in (fallback, content):
        display = {**baseline, "receipt": receipt}
        assert client.post(DISPLAYS, json=display).status_code == 204
        assert client.post(DISPLAYS, json=display).status_code == 204
    assert client.post(DISMISSALS, json={**baseline, "receipt": content}).status_code == 204
    pilot.settings.member_recommendation_strategy = "baseline-v1"
    for endpoint in (DISPLAYS, DISMISSALS):
        assert client.post(endpoint, json={**baseline, "receipt": pending}).status_code == 403
    hidden = client.get(SETTINGS).json()["hidden"]
    assert len(hidden) == 1
    undo = f"{DISMISSALS}/{hidden[0]['recipe_id']}"
    assert client.delete(undo, headers=settings_headers(client)).status_code == 204
    export = client.get(f"{SHELF}/export", headers=settings_headers(client)).json()
    assert export["dismissals"] == []
    assert len(export["exposures"]) == 2
    assert {row["strategy"] for row in export["exposures"]} == {"baseline-v1", "content-v2"}
    for row in export["exposures"]:
        assert row["artifact_version"] == row["strategy"]
        assert row["recipe_version_id"] == str(version)
        assert row["undone_at"] is not None


def test_settings_and_display_operations_require_the_session_and_csrf(pilot: Pilot) -> None:
    client = pilot.client
    display = _enroll(client)
    headers = settings_headers(client)
    del client.headers["X-CSRF-Token"]
    for response in [
        client.put(SETTINGS, json=OPT_IN, headers=headers),
        client.post(DISPLAYS, json=display),
        client.post(DISMISSALS, json=display),
        client.delete(f"{DISMISSALS}/{SAVED}", headers=headers),
    ]:
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "invalid_csrf"
    client.cookies.clear()
    assert client.get(SETTINGS).status_code == 401
    assert client.post(DISPLAYS, json=display).status_code == 401
    assert client.post(DISMISSALS, json=display).status_code == 401
    assert not pilot.exposures()


def _hide_first_recipe(client: TestClient) -> str:
    display = _enroll(client)
    assert client.post(DISPLAYS, json=display).status_code == 204
    assert client.post(DISMISSALS, json=display).status_code == 204
    return f"{DISMISSALS}/{client.get(SETTINGS).json()['hidden'][0]['recipe_id']}"


def _assert_stale(client: TestClient, undo: str, headers: dict[str, str]) -> None:
    for response in (
        client.put(SETTINGS, json={"personalized": False, "contribute": True}, headers=headers),
        client.delete(undo, headers=headers),
        client.get(f"{SHELF}/export?page=2", headers=headers),
    ):
        assert response.status_code == 412
        assert response.json()["error"]["code"] == "stale_recommendation_settings"


def test_stale_or_unquoted_revision_cannot_change_choices_undo_or_export(pilot: Pilot) -> None:
    client = pilot.client
    undo = _hide_first_recipe(client)
    stale = settings_headers(client)
    updated = set_recommendation_choices(client, contribute=True).json()
    current = {"If-Match": f'"{updated["revision"]}"'}
    assert stale != current
    for headers in ({}, {"If-Match": updated["revision"]}, {"If-Match": "*"}, stale):
        _assert_stale(client, undo, headers)
    choices = client.get(SETTINGS).json()
    assert choices["personalized"] and choices["contribute"]
    assert choices["hidden"] == updated["hidden"]
    assert client.delete(undo, headers=current).status_code == 204


def test_revision_cannot_cross_sessions_or_accounts(pilot: Pilot) -> None:
    client = pilot.client
    authenticate_client(client, pilot.bob)
    other_account = settings_headers(client)
    authenticate_client(client, pilot.alice)
    # Neither account has saved settings yet.
    _assert_stale(client, f"{DISMISSALS}/{SAVED}", other_account)
    undo = _hide_first_recipe(client)
    first_session = settings_headers(client)
    second = MemberCredentials(
        pilot.alice.user_id, generate_opaque_token(), generate_opaque_token()
    )
    now = datetime.now(UTC)
    with Session(pilot.engine) as session, session.begin():
        session.add(
            UserSession(
                user_id=second.user_id,
                token_digest=token_digest(second.session_token),
                csrf_token_digest=token_digest(second.csrf_token),
                expires_at=now + timedelta(hours=1),
                last_seen_at=now,
            )
        )
    authenticate_client(client, second)
    _assert_stale(client, undo, first_session)
    _assert_stale(client, undo, other_account)
    choices = client.get(SETTINGS).json()
    assert choices["personalized"] and not choices["contribute"]
    assert len(choices["hidden"]) == 1
    assert client.delete(undo, headers=settings_headers(client)).status_code == 204


def test_receipt_cannot_change_actor_order_version_or_strategy(pilot: Pilot) -> None:
    client = pilot.client
    display = _enroll(client)
    token = display["receipt"]
    assert (
        client.put(
            SETTINGS,
            json={**OPT_IN, "user_id": str(pilot.bob.user_id)},
            headers=settings_headers(client),
        ).status_code
        == 422
    )
    for invalid in (
        {"receipt": ("Z" if token[0] != "Z" else "A") + token[1:]},
        {"position": 1},
        {"recipe_version_id": str(SAVED)},
    ):
        for endpoint in (DISPLAYS, DISMISSALS):
            response = client.post(endpoint, json={**display, **invalid})
            assert response.status_code == 409
            assert response.json()["error"]["code"] == "invalid_recommendation_display"
    for invalid in (
        {"position": 4},
        {"strategy": "featured-v1"},
        {"user_id": str(pilot.bob.user_id)},
    ):
        for endpoint in (DISPLAYS, DISMISSALS):
            assert client.post(endpoint, json={**display, **invalid}).status_code == 422
    authenticate_client(client, pilot.bob)
    set_recommendation_choices(client, track_displays=True)
    assert client.post(DISPLAYS, json=display).status_code == 409
    assert client.post(DISMISSALS, json=display).status_code == 409
    assert not pilot.exposures()


def test_only_acknowledged_positions_count_once_even_on_concurrent_retries(pilot: Pilot) -> None:
    client = pilot.client
    settings = set_recommendation_choices(client, track_displays=True).json()
    editorial = client.get("/api/recipes/featured").json()["items"]
    assert settings["featured_version_ids"] == [item["id"] for item in editorial]
    featured = {
        "receipt": settings["featured_receipt"],
        "position": 2,
        "recipe_version_id": editorial[2]["id"],
    }
    ranking = client.get(SHELF).json()
    display = _display(ranking, 1)
    assert not pilot.exposures()
    start = Barrier(2, timeout=10)

    def acknowledge() -> None:
        start.wait()
        assert client.post(DISPLAYS, json=display).status_code == 204

    with ThreadPoolExecutor(max_workers=2) as executor:
        retries = [executor.submit(acknowledge) for _ in range(2)]
        for retry in retries:
            retry.result(timeout=15)
    assert client.post(DISPLAYS, json=featured).status_code == 204
    assert client.post(DISPLAYS, json=featured).status_code == 204
    assert client.post(DISMISSALS, json=featured).status_code == 409
    # Explicit feedback on a different position does not create an estimated display.
    assert client.post(DISMISSALS, json=_display(ranking, 0)).status_code == 204
    exposures = pilot.exposures()
    assert len(exposures) == 2
    assert {(row.position, row.strategy, str(row.recipe_version_id)) for row in exposures} == {
        (1, "baseline-v1", display["recipe_version_id"]),
        (2, "featured-v1", editorial[2]["id"]),
    }
    for row in exposures:
        assert row.artifact_version == row.strategy and row.policy == "local-v1"
        assert not row.contribute and row.user_id == pilot.alice.user_id


def test_changing_contribution_revokes_receipts_without_relabeling_previous_displays(
    pilot: Pilot,
) -> None:
    client = pilot.client
    first = _enroll(client)
    assert client.post(DISPLAYS, json=first).status_code == 204
    pending = _display(client.get(SHELF).json())
    set_recommendation_choices(client, contribute=True, track_displays=True)
    assert client.post(DISPLAYS, json=pending).status_code == 409
    second = _display(client.get(SHELF).json(), 1)
    assert client.post(DISPLAYS, json=second).status_code == 204
    set_recommendation_choices(client, track_displays=True)
    assert client.post(DISMISSALS, json=second).status_code == 409
    assert sorted((row.position, row.contribute) for row in pilot.exposures()) == [
        (0, False),
        (1, True),
    ]


def test_expired_and_revoked_receipts_never_authorize_feedback(
    pilot: Pilot, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = pilot.client
    issued = datetime.now(UTC).replace(microsecond=0)
    now = issued
    monkeypatch.setattr(recommendation_pilot, "utc_now", lambda: now)
    display = _enroll(client)
    now = issued + timedelta(minutes=15, seconds=-1)
    assert client.post(DISPLAYS, json=display).status_code == 204
    now = issued + timedelta(minutes=15)
    assert client.post(DISPLAYS, json=display).status_code == 409
    assert client.post(DISMISSALS, json=display).status_code == 409
    fresh = _display(client.get(SHELF).json())
    assert client.post(DISPLAYS, json=fresh).status_code == 204
    set_recommendation_choices(client, personalized=False)
    assert client.post(DISPLAYS, json=fresh).status_code == 403
    assert client.post(DISMISSALS, json=fresh).status_code == 403
    set_recommendation_choices(client, track_displays=True)
    assert client.post(DISPLAYS, json=fresh).status_code == 409
    assert client.post(DISMISSALS, json=fresh).status_code == 409
    assert not client.get(SETTINGS).json()["hidden"]


@pytest.mark.parametrize("contribute", [False, True])
@pytest.mark.parametrize(("operator", "tracking"), [(False, False), (True, False), (True, True)])
def test_immediate_dismissal_and_undo_need_no_display_or_contribution(
    pilot: Pilot, operator: bool, tracking: bool, contribute: bool
) -> None:
    client = pilot.client
    pilot.settings.recommendation_collection_enabled = operator
    choices = set_recommendation_choices(
        client, contribute=contribute, track_displays=tracking
    ).json()
    assert bool(choices["featured_receipt"]) is tracking
    ranking = client.get(SHELF).json()
    first, second = _display(ranking), _display(ranking, 1)
    recipe_id = ranking["items"][0]["recipe"]["recipe_id"]
    if not tracking:
        assert client.post(DISPLAYS, json=first).status_code == 403
    assert client.post(DISMISSALS, json=first).status_code == 204
    export = client.get(f"{SHELF}/export", headers=settings_headers(client)).json()
    assert export["track_displays"] is tracking
    assert export["contribute"] is contribute
    assert export["exposures"] == []
    assert [d["recipe_id"] for d in export["dismissals"]] == [recipe_id]

    undo = f"{DISMISSALS}/{recipe_id}"
    assert client.delete(undo, headers=settings_headers(client)).status_code == 204
    # Undo invalidates delayed retries of this recipe only, even on the same receipt.
    assert client.post(DISMISSALS, json=first).status_code == 409
    assert client.post(DISMISSALS, json=second).status_code == 204
    other_id = ranking["items"][1]["recipe"]["recipe_id"]
    assert [d["recipe_id"] for d in client.get(SETTINGS).json()["hidden"]] == [other_id]
    assert not pilot.exposures()


def test_dismissal_and_undo_are_separate_from_exact_version_preferences(pilot: Pilot) -> None:
    client = pilot.client
    set_recommendation_choices(client)
    ranking = client.get(SHELF).json()
    display = _display(ranking)
    recipe = ranking["items"][0]["recipe"]
    undo = f"{DISMISSALS}/{recipe['recipe_id']}"
    earlier = _display(client.get(SHELF).json())
    assert earlier["recipe_version_id"] == display["recipe_version_id"]
    assert client.post(DISPLAYS, json=display).status_code == 403
    assert client.post(DISMISSALS, json={**display, "reason": "free text"}).status_code == 422
    dismissal_body = {**display, "reason": "taste"}
    assert client.post(DISMISSALS, json=dismissal_body).status_code == 204
    assert client.post(DISMISSALS, json=dismissal_body).status_code == 204
    assert client.post(DISMISSALS, json={**display, "reason": "seen"}).status_code == 409
    with Session(pilot.engine) as session:
        dismissal = session.scalars(
            select(RecommendationDismissal).where(
                RecommendationDismissal.user_id == pilot.alice.user_id
            )
        ).one()
        assert dismissal.recipe_id == UUID(recipe["recipe_id"])
        assert dismissal.recipe_version_id == UUID(recipe["id"])
        assert dismissal.reason == "taste"
        events = session.scalars(
            select(PreferenceEvent).where(PreferenceEvent.user_id == pilot.alice.user_id)
        )
        assert [(e.event_type, e.recipe_version_id) for e in events] == [("save", SAVED)]
    for route in (SHELF, PREVIEW):
        assert recipe["recipe_id"] not in {
            i["recipe"]["recipe_id"] for i in client.get(route).json()["items"]
        }
    authenticate_client(client, pilot.bob)
    client.delete(undo, headers=settings_headers(client)).raise_for_status()
    authenticate_client(client, pilot.alice)
    assert client.get(SETTINGS).json()["hidden"] == [
        {"recipe_id": recipe["recipe_id"], "title": recipe["title"]}
    ]
    assert client.delete(undo, headers=settings_headers(client)).status_code == 204
    assert client.post(DISMISSALS, json=dismissal_body).status_code == 409
    assert client.post(DISMISSALS, json=earlier).status_code == 409
    restored = client.get(SHELF).json()
    assert restored["items"] == ranking["items"]
    again = _display(restored)
    assert client.post(DISMISSALS, json=again).status_code == 204
    set_recommendation_choices(client, personalized=False)
    pilot.settings.recommendation_collection_enabled = False
    assert client.delete(undo, headers=settings_headers(client)).status_code == 204
    assert not client.get(SETTINGS).json()["hidden"]
    assert not pilot.exposures()


def test_restored_dismissals_are_private_and_expire_without_purging_active_ones(
    pilot: Pilot, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = pilot.client
    now = datetime.now(UTC)
    monkeypatch.setattr(recommendation_pilot, "utc_now", lambda: now)
    set_recommendation_choices(client)
    ranking = client.get(SHELF).json()
    first, second = _display(ranking), _display(ranking, 1)
    restored_id = UUID(ranking["items"][0]["recipe"]["recipe_id"])
    active_id = UUID(ranking["items"][1]["recipe"]["recipe_id"])
    assert client.post(DISMISSALS, json={**first, "reason": "taste"}).status_code == 204
    now += timedelta(minutes=1)
    undo = f"{DISMISSALS}/{restored_id}"
    assert client.delete(undo, headers=settings_headers(client)).status_code == 204
    assert client.post(DISMISSALS, json=second).status_code == 204
    export = client.get(f"{SHELF}/export", headers=settings_headers(client)).json()
    assert [d["recipe_id"] for d in export["dismissals"]] == [str(active_id)]
    assert not export["exposures"]

    key = (pilot.alice.user_id, restored_id)
    expiry = now + timedelta(minutes=15)
    with Session(pilot.engine) as session, session.begin():
        restored = session.get(RecommendationDismissal, key)
        assert restored and restored.restored_at == now and restored.reason is None
        assert purge_restored_dismissals(session, expiry - timedelta(microseconds=1)) == 0
        assert purge_restored_dismissals(session, expiry) == 1
        assert purge_restored_dismissals(session, expiry) == 0
    with Session(pilot.engine) as session:
        assert session.get(RecommendationDismissal, key) is None
        active = session.get(RecommendationDismissal, (pilot.alice.user_id, active_id))
        assert active and active.restored_at is None


def test_expired_displays_are_excluded_from_export_and_purged_without_undoing_feedback(
    pilot: Pilot, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = pilot.client
    first_seen = datetime.now(UTC) - timedelta(days=31)
    now = first_seen
    monkeypatch.setattr(recommendation_pilot, "utc_now", lambda: now)
    first = _enroll(client)
    assert client.post(DISPLAYS, json=first).status_code == 204
    assert client.post(DISMISSALS, json=first).status_code == 204
    now += timedelta(days=2)
    recent = _display(client.get(SHELF).json())
    assert client.post(DISPLAYS, json=recent).status_code == 204
    assert len(pilot.exposures()) == 2

    headers = settings_headers(client)
    export = client.get(f"{SHELF}/export", headers=headers)
    assert str(pilot.alice.user_id) not in export.text
    assert "user_id" not in export.json()
    assert export.json()["track_displays"]
    assert export.headers["cache-control"] == "private, no-store"
    assert "receipt" not in export.text
    assert [e["recipe_version_id"] for e in export.json()["exposures"]] == [
        recent["recipe_version_id"]
    ]
    assert [d["recipe_version_id"] for d in export.json()["dismissals"]] == [
        first["recipe_version_id"]
    ]

    expiry = first_seen + timedelta(days=30)
    with Session(pilot.engine) as session, session.begin():
        assert purge_expired_exposures(session, expiry - timedelta(seconds=1)) == 0
        assert purge_expired_exposures(session, expiry) == 1
        assert purge_expired_exposures(session, expiry) == 0
    assert [str(e.recipe_version_id) for e in pilot.exposures()] == [recent["recipe_version_id"]]
    assert client.get(f"{SHELF}/export", headers=headers).json() == export.json()
    authenticate_client(client, pilot.bob)
    assert client.get(f"{SHELF}/export", headers=headers).status_code == 412
    other = client.get(
        f"{SHELF}/export",
        headers=settings_headers(client),
        params={"user_id": str(pilot.alice.user_id)},
    ).json()
    assert not other["exposures"] and not other["dismissals"]


@pytest.mark.parametrize("endpoint", [DISPLAYS, DISMISSALS])
def test_account_deleted_after_authentication_cannot_write_a_late_event(
    pilot: Pilot, endpoint: str
) -> None:
    client = pilot.client
    display = _enroll(client)
    app = client.app
    assert isinstance(app, FastAPI)

    def resolve_then_delete(session: SessionDependency) -> AuthenticatedSession:
        # Commit deletion between cookie resolution and the route's actor lock.
        now = datetime.now(UTC)
        authenticated = resolve_authenticated_session(
            session,
            raw_session_token=pilot.alice.session_token,
            now=now,
            touch=False,
        )
        assert authenticated is not None
        with Session(pilot.engine) as deleting, deleting.begin():
            tombstone_member_from_durable_deletion_evidence(
                deleting, user_id=authenticated.user_id, deleted_at=now
            )
        return authenticated

    app.dependency_overrides[get_optional_untouched_authenticated_session] = resolve_then_delete
    assert client.post(endpoint, json=display).status_code == 401
    assert not pilot.exposures()
    with Session(pilot.engine) as session:
        assert session.get(RecommendationSettings, pilot.alice.user_id) is None
