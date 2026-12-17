"""Bind a manual or opt-in sandbox publication to two exact GitHub checks."""

from __future__ import annotations

import json
import os
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen


def _github(path: str, **params: str) -> dict:
    repository = os.environ["GITHUB_REPOSITORY"]
    request = Request(
        f"https://api.github.com/repos/{repository}/actions/{path}?{urlencode(params)}",
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {os.environ['ACTIONS_READ_TOKEN']}",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urlopen(request, timeout=20) as response:
        return json.load(response)


def select(event: dict, commit: str) -> tuple[int, int] | None:
    repository = os.environ["GITHUB_REPOSITORY"]
    branch = event["repository"]["default_branch"]
    trigger = event.get("workflow_run")
    automatic = os.environ["GITHUB_EVENT_NAME"] == "workflow_run"
    if automatic and not (
        os.environ["AUTO_DEPLOY"] == "true"
        and branch == "main"
        and commit == os.environ["GITHUB_SHA"]
        and trigger
        and trigger["event"] == "push"
        and trigger["head_repository"]["full_name"] == repository
        and trigger["head_branch"] == branch
        and trigger["head_sha"] == commit
        and trigger["conclusion"] == "success"
    ):
        return None

    runs = []
    for workflow in ("ci.yml", "release-rehearsal.yml"):
        payload = _github(
            f"workflows/{workflow}/runs",
            branch=branch,
            head_sha=commit,
            per_page="100",
            **({"event": "push"} if automatic else {"status": "success"}),
        )
        matches = [
            run
            for run in payload["workflow_runs"]
            if run["head_sha"] == commit
            and run["head_branch"] == branch
            and run["event"] in ({"push"} if automatic else {"push", "workflow_dispatch"})
            and run["head_repository"]["full_name"] == repository
        ]
        # Never let an older green push mask a newer failed or running push.
        latest = max(matches, key=lambda run: run["id"], default=None)
        if not latest or latest["status"] != "completed" or latest["conclusion"] != "success":
            if automatic:
                return None
            raise SystemExit(f"No successful exact-commit {workflow} run on the default branch.")
        runs.append(latest)

    if automatic:
        if not any(
            (run["id"], run["run_attempt"]) == (trigger["id"], trigger["run_attempt"])
            for run in runs
        ):
            return None
        # Both completion events can arrive together. The per-commit workflow
        # concurrency lock holds until the first publisher has uploaded its evidence.
        if _github("artifacts", name=f"portfolio-sandbox-release-{commit}")["total_count"] != 0:
            return None
    return int(runs[0]["id"]), int(runs[1]["id"])


if __name__ == "__main__":
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    selected = select(event, os.environ["EXPECTED_COMMIT"])
    if selected is None:
        print("No unpublished current revision with both push checks ready.")
    else:
        ci, rehearsal = selected
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            output.write(f"ci_run_id={ci}\nrehearsal_run_id={rehearsal}\npublish=true\n")
