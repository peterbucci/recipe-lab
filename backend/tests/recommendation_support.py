"""Drive private recommendation choices through the current member's session."""

import re

from fastapi.testclient import TestClient
from httpx import Response

SETTINGS = "/api/my/recommendations/settings"


def settings_headers(client: TestClient) -> dict[str, str]:
    revision = client.get(SETTINGS).raise_for_status().json()["revision"]
    assert re.fullmatch("[0-9a-f]{64}", revision)
    return {"If-Match": f'"{revision}"'}


def set_recommendation_choices(
    client: TestClient,
    *,
    personalized: bool = True,
    contribute: bool = False,
    track_displays: bool = False,
) -> Response:
    response: Response = client.put(
        SETTINGS,
        headers=settings_headers(client),
        json={
            "personalized": personalized,
            "contribute": contribute,
            "track_displays": track_displays,
        },
    )
    return response.raise_for_status()
