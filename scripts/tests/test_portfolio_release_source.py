import hashlib
import io
import json
from unittest.mock import MagicMock, patch
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from scripts import portfolio_release_source as source

HEAD = "a" * 40
OLD = "b" * 40
TOKEN = "test-only"
NAME = f"portfolio-sandbox-release-{HEAD}"


def evidence():
    images = {}
    for role, digit in (("frontend", "a"), ("backend", "b")):
        digest = "sha256:" + digit * 64
        images[role] = {
            "registry_digest": digest,
            "local_image_id": "sha256:" + ("c" if digit == "a" else "d") * 64,
            "reference": f"ghcr.io/peterbucci/recipe-lab-{role}@{digest}",
        }
    return {
        "images": images,
        "schema_version": 1,
        "status": "published",
        "source": {
            "commit": HEAD,
            "repository": "peterbucci/recipe-lab",
            "required_runs": {"ci": 14, "release_rehearsal": 15},
        },
        "verification": {
            "production_image_gate": "passed",
            "published_digest_pull": "passed",
            "published_digest_scan": "passed",
            "scanners": ["vulnerability", "secret"],
            "severity_gate": ["HIGH", "CRITICAL"],
        },
        "workflow": {"run_id": 16, "run_attempt": 1},
    }


def run(workflow, run_id, event="push"):
    return {
        "id": run_id,
        "run_attempt": 1,
        "head_sha": HEAD,
        "event": event,
        "head_branch": "main",
        "path": f".github/workflows/{workflow}",
        "repository": {"full_name": source.REPOSITORY},
        "head_repository": {"full_name": source.REPOSITORY},
        "status": "completed",
        "conclusion": "success",
    }


def encode(data):
    return json.dumps(data).encode()


def responses(*, files=None, artifact=None, publish=None, ci=None, rehearsal=None, tip=HEAD):
    stream = io.BytesIO()
    with ZipFile(stream, "w", compression=ZIP_DEFLATED) as archive:
        for name, body in (files or {"release-evidence.json": encode(evidence())}).items():
            archive.writestr(name, body)
    raw = stream.getvalue()
    item = {
        "id": 123,
        "name": NAME,
        "workflow_run": {"id": 16, "head_branch": "main", "head_sha": HEAD},
        "digest": "sha256:" + hashlib.sha256(raw).hexdigest(),
        "size_in_bytes": len(raw),
        "expired": False,
    }
    publication = run("publish-portfolio-sandbox.yml", 16, "workflow_run")
    return [
        encode({"ref": "refs/heads/main", "object": {"type": "commit", "sha": HEAD}}),
        encode({"artifacts": [item | (artifact or {})]}),
        encode(publication | (publish or {})),
        raw,
        encode({"workflow_runs": [run("ci.yml", 14) | (ci or {})]}),
        encode({"workflow_runs": [run("release-rehearsal.yml", 15) | (rehearsal or {})]}),
        encode({"ref": "refs/heads/main", "object": {"type": "commit", "sha": tip}}),
    ]


def test_only_matching_successful_push_gates_can_release():
    with patch.object(source, "_read", side_effect=responses()) as read:
        assert source.latest_publication(TOKEN, active_commit=OLD) == evidence()
    paths = [call.args[1] for call in read.call_args_list]
    assert paths[1:4] == [
        f"/actions/artifacts?name={NAME}",
        "/actions/runs/16",
        "/actions/artifacts/123/zip",
    ]
    for workflow, path in zip(("ci.yml", "release-rehearsal.yml"), paths[4:6], strict=True):
        query = f"branch=main&event=push&head_sha={HEAD}&per_page=1"
        assert path == f"/actions/workflows/{workflow}/runs?{query}"


def test_skip_active_missing_manual_or_incomplete_publication():
    first = responses()[0]
    with patch.object(source, "_read", side_effect=[first]):
        assert source.latest_publication(TOKEN, active_commit=HEAD) is None
    for reply in (
        [first, encode({"artifacts": []})],
        responses(publish={"event": "workflow_dispatch"}),
        responses(publish={"status": "in_progress"}),
        responses(artifact={"name": "other"}),
    ):
        with patch.object(source, "_read", side_effect=reply):
            assert source.latest_publication(TOKEN, active_commit=OLD) is None


@pytest.mark.parametrize(
    "changes",
    [
        {"artifact": {"expired": True}},
        {"artifact": {"size_in_bytes": source.ARCHIVE_LIMIT + 1}},
        {"artifact": {"digest": "sha256:" + "8" * 64}},
        {"publish": {"path": ".github/workflows/unrelated.yml"}},
        {"publish": {"conclusion": "failure"}},
        {"publish": {"run_attempt": 2}},
        {"publish": {"repository": {"full_name": "wrong/repo"}}},
        {"ci": {"head_repository": {"full_name": "fork/recipe-lab"}}},
        {"ci": {"conclusion": "failure"}},
        {"ci": {"event": "pull_request"}},
        {"ci": {"head_branch": "other"}},
        {"rehearsal": {"head_sha": OLD}},
        {"rehearsal": {"id": 25}},
        {"rehearsal": {"status": "in_progress"}},
        {"tip": OLD},
        {"files": {"../release-evidence.json": encode(evidence())}},
        {"files": {"extra": b"extra", "release-evidence.json": encode(evidence())}},
        {"files": {"release-evidence.json": encode(evidence()) + b" " * source.REPORT_LIMIT}},
    ],
)
def test_reject_unverified_publication(changes):
    with (
        patch.object(source, "_read", side_effect=responses(**changes)),
        pytest.raises(ValueError, match="verify the automatic release"),
    ):
        source.latest_publication(TOKEN, active_commit=OLD)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("schema_version", True),
        ("status", "pending"),
        ("source.commit", OLD),
        ("source.repository", "fork/recipe-lab"),
        ("source.required_runs.ci", False),
        ("workflow.run_id", 17),
        ("verification.published_digest_scan", "failed"),
        ("verification.scanners", ["vulnerability"]),
        ("images.backend.reference", "ghcr.io/peterbucci/recipe-lab-backend:main"),
        ("images.frontend.local_image_id", "sha256:bad"),
        ("images.frontend.registry_digest", "sha256:" + "3" * 64),
        ("unexpected", "untrusted"),
    ],
)
def test_reject_malformed_evidence(path, value):
    data = evidence()
    node = data
    *keys, last = path.split(".")
    for key in keys:
        node = node[key]
    node[last] = value
    with pytest.raises(ValueError, match="Invalid release evidence"):
        source.validate_evidence(data, HEAD, 16, 1)


def test_redirect_never_forwards_the_token_and_download_is_bounded():
    response = MagicMock(status=200)
    response.read.return_value = b"oversize"
    with patch.object(source, "build_opener") as factory:
        factory.return_value.open.return_value.__enter__.return_value = response
        with pytest.raises(ValueError):
            source._read(TOKEN, "/actions/artifacts/123/zip", 7)
        request = factory.return_value.open.call_args.args[0]
    response.read.assert_called_once_with(8)
    assert request.get_header("Authorization") == f"Bearer {TOKEN}"
    redirect = source._ArtifactRedirect()
    follow = redirect.redirect_request(request, None, 302, "", {}, "https://storage.invalid/file")
    assert not follow.has_header("Authorization")
    with pytest.raises(ValueError):
        redirect.redirect_request(request, None, 302, "", {}, "http://storage.invalid/file")


def test_network_errors_do_not_expose_details():
    with patch.object(source, "_read", side_effect=OSError("private URL")):
        with pytest.raises(ValueError, match="^Could not verify the current main revision.$"):
            source.current_main(TOKEN)
