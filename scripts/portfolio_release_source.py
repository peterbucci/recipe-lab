"""Read only the verified automatic publication for Recipe Lab's current main."""

from __future__ import annotations

import hashlib
import io
import json
import re
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zipfile import ZipFile

REPOSITORY = "peterbucci/recipe-lab"
API = f"https://api.github.com/repos/{REPOSITORY}"
PUBLISH = "publish-portfolio-sandbox.yml"
GATES = {"ci": "ci.yml", "release_rehearsal": "release-rehearsal.yml"}
COMMIT = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
ARCHIVE_LIMIT = 32 * 1024
REPORT_LIMIT = 8 * 1024


def _require(valid: bool) -> None:
    if not valid:
        raise ValueError("Release identity or verification failed.")


class _ArtifactRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _require(req.full_url.endswith("/zip") and newurl.startswith("https://"))
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _read(token: str, path: str, limit: int = 512 * 1024) -> bytes:
    request = Request(API + path, headers={"Accept": "application/vnd.github+json"})
    # The ZIP endpoint redirects to signed storage. Only the API receives this token.
    request.add_unredirected_header("Authorization", "Bearer " + token)
    with build_opener(_ArtifactRedirect).open(request, timeout=15) as response:
        body = response.read(limit + 1)
        _require(response.status == 200 and len(body) <= limit)
        return body


def current_main(token: str) -> str:
    try:
        _require(bool(token) and not any(ch.isspace() for ch in token))
        ref = json.loads(_read(token, "/git/ref/heads/main"))
        obj = ref["object"]
        _require(ref["ref"] == "refs/heads/main" and obj["type"] == "commit")
        _require(bool(COMMIT.fullmatch(obj["sha"])))
        return obj["sha"]
    except Exception:
        raise ValueError("Could not verify the current main revision.") from None


def _positive(value: int) -> int:
    _require(type(value) is int and value > 0)
    return value


def validate_evidence(data: dict, commit: str, run_id: int, attempt: int) -> dict:
    """Require exactly the sanitized schema emitted after the registry scans."""
    try:
        _require(bool(COMMIT.fullmatch(commit)))
        runs = data["source"]["required_runs"]
        images = {}
        for role in ("frontend", "backend"):
            image = data["images"][role]
            digest, local = image["registry_digest"], image["local_image_id"]
            _require(bool(DIGEST.fullmatch(digest) and DIGEST.fullmatch(local)))
            images[role] = {
                "reference": f"ghcr.io/{REPOSITORY}-{role}@{digest}",
                "registry_digest": digest,
                "local_image_id": local,
            }
        expected = {
            "schema_version": 1,
            "status": "published",
            "images": images,
            "source": {
                "commit": commit,
                "repository": REPOSITORY,
                "required_runs": {name: _positive(runs[name]) for name in GATES},
            },
            "verification": {
                "production_image_gate": "passed",
                "published_digest_pull": "passed",
                "published_digest_scan": "passed",
                "scanners": ["vulnerability", "secret"],
                "severity_gate": ["HIGH", "CRITICAL"],
            },
            "workflow": {"run_id": _positive(run_id), "run_attempt": _positive(attempt)},
        }
        # Comparing JSON also distinguishes true, 1 and 1.0.
        _require(json.dumps(data, sort_keys=True) == json.dumps(expected, sort_keys=True))
        return expected
    except Exception:
        raise ValueError("Invalid release evidence.") from None


def _verify_run(run: dict, run_id: int, commit: str, workflow: str, event: str) -> None:
    _require(
        _positive(run["id"]) == run_id
        and run["repository"]["full_name"] == run["head_repository"]["full_name"] == REPOSITORY
        and run["path"] == f".github/workflows/{workflow}"
        and run["head_branch"] == "main"
        and run["head_sha"] == commit
        and run["event"] == event
        and run["status"] == "completed"
        and run["conclusion"] == "success"
    )


def _report(token: str, artifact: dict) -> dict:
    size = _positive(artifact["size_in_bytes"])
    _require(size <= ARCHIVE_LIMIT and artifact["expired"] is False)
    archive_id = _positive(artifact["id"])
    raw = _read(token, f"/actions/artifacts/{archive_id}/zip", size)
    _require(len(raw) == size and artifact["digest"] == "sha256:" + hashlib.sha256(raw).hexdigest())
    with ZipFile(io.BytesIO(raw)) as archive:
        (entry,) = archive.infolist()
        _require(entry.filename == "release-evidence.json" and entry.file_size <= REPORT_LIMIT)
        with archive.open(entry) as stream:
            body = stream.read(REPORT_LIMIT + 1)
            _require(len(body) == entry.file_size)
            return json.loads(body)


def latest_publication(token: str, *, active_commit: str) -> dict | None:
    """Skip missing, manual or already active publications. Reject stale or invalid evidence."""
    try:
        commit = current_main(token)
        if commit == active_commit:
            return None
        # Both gate completions can trigger a run. Only one produces the release.
        name = f"portfolio-sandbox-release-{commit}"
        listing = json.loads(_read(token, f"/actions/artifacts?name={name}"))
        candidates = [
            item
            for item in listing["artifacts"]
            if item["name"] == name
            and item["workflow_run"]["head_sha"] == commit
            and item["workflow_run"]["head_branch"] == "main"
        ]
        if not candidates:
            return None
        artifact = max(candidates, key=lambda item: _positive(item["id"]))
        run_id = _positive(artifact["workflow_run"]["id"])
        run = json.loads(_read(token, f"/actions/runs/{run_id}"))
        if run["event"] != "workflow_run" or run["status"] != "completed":
            return None
        _verify_run(run, run_id, commit, PUBLISH, "workflow_run")
        report = validate_evidence(_report(token, artifact), commit, run_id, run["run_attempt"])
        for key, workflow in GATES.items():
            # Never filter by success here. A failed rerun must supersede the old success.
            path = f"/actions/workflows/{workflow}/runs"
            query = f"?branch=main&event=push&head_sha={commit}&per_page=1"
            latest = json.loads(_read(token, path + query))["workflow_runs"][0]
            _verify_run(latest, report["source"]["required_runs"][key], commit, workflow, "push")
        _require(current_main(token) == commit)
        return report
    except Exception:
        # Do not surface signed storage URLs, HTTP headers or untrusted response details.
        raise ValueError("Could not verify the automatic release.") from None
