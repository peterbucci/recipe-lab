from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from scripts import select_portfolio_release as release

REPOSITORY = Path(__file__).parents[2]
WORKFLOW = REPOSITORY / ".github" / "workflows" / "publish-portfolio-sandbox.yml"
UNIT = REPOSITORY / "deploy" / "systemd" / "recipe-lab-portfolio-sandbox.service"
ENVIRONMENT = REPOSITORY / "deploy" / "systemd" / "sandbox.env.example"
RUNBOOK = REPOSITORY / "docs" / "portfolio-sandbox-deployment.md"
REHEARSAL_WORKFLOW = REPOSITORY / ".github" / "workflows" / "release-rehearsal.yml"


def test_release_workflow_is_opt_in_least_privilege_and_exact_commit_gated() -> None:
    workflow = WORKFLOW.read_text(encoding="utf-8")

    config = yaml.load(workflow, Loader=yaml.BaseLoader)
    assert set(config["on"]) == {"workflow_dispatch", "workflow_run"}
    assert config["on"]["workflow_run"] == {
        "branches": ["main"],
        "types": ["completed"],
        "workflows": ["CI", "Release rehearsal"],
    }
    jobs = config["jobs"]
    assert "vars.RECIPE_LAB_AUTO_DEPLOY == 'true'" in jobs["select"]["if"]
    assert "github.event.workflow_run.head_sha == github.sha" in jobs["select"]["if"]
    assert '&& "$CONFIRM_PUBLISH" != "true"' in workflow
    assert jobs["verify"]["if"] == "needs.select.outputs.publish == 'true'"
    assert jobs["publish"]["permissions"] == {"packages": "write"}
    assert jobs["publish"]["environment"] == "portfolio-sandbox-release"
    assert (
        "github.event.workflow_run.head_sha || inputs.expected_commit"
        in (config["concurrency"]["group"])
    )
    assert workflow.index("git ls-remote") < workflow.index("docker/login-action@")
    assert '"$current" != "$SOURCE_COMMIT"' in workflow
    assert "workflow_dispatch:" in workflow
    assert "pull_request:" not in workflow
    assert "push:" not in workflow
    assert "permissions: {}" in workflow
    assert "actions: read" in workflow
    assert "contents: read" in workflow
    assert "packages: write" in workflow
    assert "expected_commit must be a full lowercase commit SHA" in workflow
    assert "python scripts/select_portfolio_release.py" in workflow
    assert "git merge-base --is-ancestor" in workflow


@pytest.fixture
def gates(monkeypatch):
    repository = {"full_name": "peterbucci/recipe-lab", "default_branch": "main"}
    sha = "a" * 40
    monkeypatch.setenv("GITHUB_REPOSITORY", repository["full_name"])
    monkeypatch.setenv("GITHUB_SHA", sha)
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_run")
    monkeypatch.setenv("AUTO_DEPLOY", "true")
    run = {
        "id": 4,
        "head_repository": repository,
        "head_sha": sha,
        "head_branch": "main",
        "event": "push",
        "conclusion": "success",
        "status": "completed",
        "run_attempt": 1,
    }
    responses = {
        "workflows/ci.yml/runs": {"workflow_runs": [run.copy()]},
        "workflows/release-rehearsal.yml/runs": {"workflow_runs": [dict(run, id=5)]},
        "artifacts": {"total_count": 0},
    }

    def github(path, **params):
        if path == "artifacts":
            assert params == {"name": f"portfolio-sandbox-release-{sha}"}
        else:
            assert params["branch"] == "main" and params["head_sha"] == sha
            if "workflow_run" in event:
                assert params["event"] == "push" and "status" not in params
        return responses[path]

    event = {"repository": repository, "workflow_run": run}
    monkeypatch.setattr(release, "_github", github)
    return event, sha, responses


@pytest.mark.parametrize("trigger", [4, 5])
def test_later_check_can_publish_once_and_only_when_enabled(gates, monkeypatch, trigger):
    event, sha, responses = gates
    event["workflow_run"]["id"] = trigger
    monkeypatch.setenv("AUTO_DEPLOY", "false")
    assert release.select(event, sha) is None
    monkeypatch.setenv("AUTO_DEPLOY", "true")
    assert release.select(event, sha) == (4, 5)
    responses["artifacts"]["total_count"] = 1
    assert release.select(event, sha) is None


@pytest.mark.parametrize(
    "change",
    [
        {"head_repository": {"full_name": "someone/fork"}},
        {"head_sha": "b" * 40},
        {"head_branch": "feature"},
        {"conclusion": "failure"},
        {"event": "pull_request"},
        {"event": "workflow_dispatch"},
        {"run_attempt": 2},
        {"id": 3},
    ],
)
def test_untrusted_or_outdated_completion_cannot_publish(gates, change):
    event, sha, _ = gates
    event["workflow_run"].update(change)
    assert release.select(event, sha) is None


def test_incomplete_or_stale_push_gate_never_uses_older_green_run(gates, monkeypatch):
    event, sha, responses = gates
    runs = responses["workflows/release-rehearsal.yml/runs"]["workflow_runs"]
    original = runs.pop()
    assert release.select(event, sha) is None
    runs.append(original)
    runs.append(dict(original, id=6, status="in_progress", conclusion=None))
    assert release.select(event, sha) is None
    runs[-1].update(status="completed", conclusion="failure")
    assert release.select(event, sha) is None
    runs.pop()
    monkeypatch.setenv("GITHUB_SHA", "b" * 40)
    assert release.select(event, sha) is None


def test_manual_release_accepts_prior_revision_with_verified_dispatch_gates(gates, monkeypatch):
    event, sha, responses = gates
    del event["workflow_run"]
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")
    monkeypatch.setenv("GITHUB_SHA", "b" * 40)
    monkeypatch.setenv("AUTO_DEPLOY", "false")
    runs = responses["workflows/ci.yml/runs"]["workflow_runs"]
    runs[0]["event"] = "workflow_dispatch"
    assert release.select(event, sha) == (4, 5)
    runs.clear()
    with pytest.raises(SystemExit, match="No successful exact-commit"):
        release.select(event, sha)


def test_release_workflow_verifies_the_registry_digests_and_resumes_safely() -> None:
    workflow = WORKFLOW.read_text(encoding="utf-8")

    assert 'tag="sha-${SOURCE_COMMIT}"' in workflow
    assert "publish_or_resume" in workflow
    assert "already identifies different image content" in workflow
    assert 'docker pull "$backend_reference"' in workflow
    assert 'docker pull "$frontend_reference"' in workflow
    assert '"$reference"; then' in workflow
    assert '"published_digest_pull": "passed"' in workflow
    assert '"published_digest_scan": "passed"' in workflow
    assert "Deploy only these digest-qualified references" in workflow


def test_release_rehearsal_tracks_every_portfolio_supervisor_boundary() -> None:
    workflow = REHEARSAL_WORKFLOW.read_text(encoding="utf-8")

    for path in (
        "scripts/rehearse_portfolio_sandbox.py",
        "scripts/run_portfolio_sandbox.py",
        "scripts/tests/test_rehearse_portfolio_sandbox.py",
        "scripts/tests/test_run_portfolio_sandbox.py",
    ):
        assert workflow.count(f"- {path}") == 2


def test_release_rehearses_expiry_with_scanned_images_before_community_startup() -> None:
    script = (REPOSITORY / "scripts" / "run_release_rehearsal.sh").read_text(encoding="utf-8")
    check = script.index("python -m scripts.rehearse_portfolio_sandbox")
    assert script.index("scan_image \\\n  rollback_frontend") < check
    assert check < script.index("section 'Start isolated identity and application services'")
    command = script[check:].split("\n\n", 1)[0]
    assert '--backend-image "$candidate_backend_id"' in command
    assert '--frontend-image "$candidate_frontend_id"' in command


def test_host_service_preserves_the_fail_stop_and_proxy_boundaries() -> None:
    unit = UNIT.read_text(encoding="utf-8")
    environment = ENVIRONMENT.read_text(encoding="utf-8")

    assert "RestartPreventExitStatus=78" in unit
    assert "StartLimitIntervalSec=5min" in unit
    assert "StartLimitBurst=3" in unit
    assert "RestartSec=15s" in unit
    assert "--lifetime-seconds 86400" in unit
    assert "LimitCORE=0" in unit
    assert "MemoryMax=256M" in unit
    assert "MemorySwapMax=0" in unit
    assert "TasksMax=64" in unit
    assert "--heartbeat-directory /run/recipe-lab-sandbox" in unit
    assert "--state-directory /var/lib/recipe-lab-sandbox" in unit
    assert "--trusted-proxy-cidrs ${RECIPE_LAB_TRUSTED_PROXY_CIDRS}" in unit
    assert "--listen-host ${RECIPE_LAB_LISTEN_HOST}" in unit
    assert "0.0.0.0" not in unit
    assert "TRUSTED_PROXY_PROOF_SECRET=<64-lowercase-hex-characters-generated-on-host>" in (
        environment
    )


def test_runbook_keeps_readiness_proof_and_public_routing_fail_closed() -> None:
    runbook = RUNBOOK.read_text(encoding="utf-8")

    assert "path: /readyz" in runbook
    assert "timeout: 7s" in runbook
    assert "X-Recipe-Lab-Proxy-Proof" in runbook
    assert "TRUSTED_PROXY_PROOF_SECRET" in runbook
    assert "accessLogs: false" in runbook
    assert "recipe-lab-sandbox-https-redirect" in runbook
    assert "Keep `recipe-lab-sandbox-proxy-proof`" in runbook
    assert "Keep `supervisor.lock`" in runbook
    assert "Do not use `docker system prune`" in runbook


def test_https_demo_uses_one_proxy_owned_budget_across_content_resets() -> None:
    runbook = RUNBOOK.read_text(encoding="utf-8")
    example = runbook.split("```yaml\n", 1)[1].split("\n```", 1)[0]
    http = yaml.safe_load(example)["http"]
    middleware = http["middlewares"]
    router = http["routers"]["recipe-lab-sandbox"]

    # The proxy must replace any user-supplied bucket name before grouping requests.
    proof = "recipe-lab-sandbox-proxy-proof"
    limit = "recipe-lab-sandbox-limit"
    assert router["middlewares"] == [proof, limit, "recipe-lab-sandbox-staging-auth"]
    assert middleware[proof]["headers"]["customRequestHeaders"]["X-Recipe-Lab-Bucket"] == (
        "portfolio"
    )
    assert middleware[limit]["rateLimit"] == {
        "average": 20,
        "period": "1s",
        "burst": 80,
        "sourceCriterion": {"requestHeaderName": "X-Recipe-Lab-Bucket"},
    }
    assert router["observability"] == {"accessLogs": False, "metrics": False, "tracing": False}


def test_runbook_maps_classic_and_containerd_runtime_image_identities() -> None:
    runbook = RUNBOOK.read_text(encoding="utf-8")

    assert "resolve_runtime_id" in runbook
    assert "Docker 29's containerd image store" in runbook
    assert "docker buildx imagetools inspect --raw" in runbook
    assert 'json.load(sys.stdin)["config"]["digest"]' in runbook
    assert '"$manifest_config_id" = "$expected_config_id"' in runbook
    assert "docker image inspect --format '{{.Id}}' \"$runtime_id\"" in runbook
