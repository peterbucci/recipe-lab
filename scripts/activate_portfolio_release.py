"""Select a verified release between visits. Installed separately from the checkout.

Run as the sandbox service user before each start. Never stop a service, change
routing, remove containers, or carry a database across the release boundary.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

if __name__ == "__main__" and not __package__:
    # Isolated Python ignores the current checkout. Only import the installed helper.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import portfolio_release_source as source
else:
    from scripts import portfolio_release_source as source

ROOT = Path("/opt/recipe-lab")
STATE = Path("/var/lib/recipe-lab-sandbox")
KEY = Path("/etc/recipe-lab/release-reader")
LABEL = "org.recipe-lab.portfolio-generation"
ROLES = ("backend", "frontend")
PINS = ".git/recipe-lab-images.env"
REPORT = ".git/recipe-lab-release.json"
# Changes to code executed on the host or to the release policy need host review.
HOST_PATHS = (
    ".",
    ":(exclude)frontend",
    ":(exclude)backend",
    ":(exclude)ml",
    ":(exclude)docs",
    ":(exclude)README.md",
)


def _require(ok: bool) -> None:
    if not ok:
        raise ValueError("Unverified deployment input.")


def command(*args: str, cwd: Path | None = None, timeout: int = 180) -> str:
    # Do not pass the service's environment file to Git, Docker or the rehearsal.
    return subprocess.run(
        args,
        cwd=cwd,
        check=True,
        env={
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": str(STATE),
            # The check unit has a private /tmp that disappears on exit.
            "TRIVY_CACHE_DIR": "/tmp/recipe-lab-trivy",
            "GOMEMLIMIT": "768MiB",
            "GIT_TERMINAL_PROMPT": "0",
            "PYTHONDONTWRITEBYTECODE": "1",
        },
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        timeout=timeout,
    ).stdout.strip()


def _runtime_id(image: dict, *, pull: bool) -> str:
    ref = image["reference"]
    if pull:
        command("docker", "pull", ref)
    inspect = ("docker", "image", "inspect", "--format", "{{.Id}}")
    identity = command(*inspect, ref)
    if identity != image["local_image_id"]:
        _require(identity == image["registry_digest"])
        manifest = command("docker", "buildx", "imagetools", "inspect", "--raw", ref)
        _require(json.loads(manifest)["config"]["digest"] == image["local_image_id"])
    _require(command(*inspect, identity) == identity)
    return identity


def _pins(images: dict[str, str]) -> str:
    return "".join(f"RECIPE_LAB_{role.upper()}_IMAGE_ID={images[role]}\n" for role in ROLES)


def _empty() -> bool:
    for kind in ("container", "network", "volume"):
        flags = ("--all",) if kind == "container" else ()
        if command("docker", kind, "ls", "--quiet", *flags, "--filter", f"label={LABEL}"):
            return False
    return True


def _checkout(path: Path, previous: str, commit: str) -> None:
    command(
        "git",
        "clone",
        "--filter=blob:none",
        "--no-checkout",
        "--single-branch",
        "--branch",
        "main",
        f"https://github.com/{source.REPOSITORY}.git",
        str(path),
    )
    _require(command("git", "rev-parse", "HEAD", cwd=path) == commit)
    command("git", "merge-base", "--is-ancestor", previous, commit, cwd=path)
    command("git", "diff", "--quiet", previous, commit, "--", *HOST_PATHS, cwd=path)
    command("git", "checkout", "--detach", commit, cwd=path)
    _require(command("git", "rev-parse", "HEAD", cwd=path) == commit)


def _verify_rollback(active: Path) -> None:
    data = json.loads((active / REPORT).read_text(encoding="utf-8"))
    report = source.validate_evidence(
        data, active.name, data["workflow"]["run_id"], data["workflow"]["run_attempt"]
    )
    ids = {}
    for role in ROLES:
        image = report["images"][role]
        ids[role] = _runtime_id(image, pull=False)
        command(
            "trivy",
            "image",
            "--parallel",
            "2",
            "--image-src",
            "remote",
            "--scanners",
            "vuln,secret",
            "--severity",
            "HIGH,CRITICAL",
            "--exit-code",
            "1",
            "--no-progress",
            "--output",
            os.devnull,
            image["reference"],
            timeout=300,
        )
    _require((active / PINS).read_text(encoding="ascii") == _pins(ids))


def _rehearse(path: Path, ids: dict[str, str]) -> None:
    command(
        str(ROOT / "tooling/rehearsal-venv/bin/python"),
        "-m",
        "scripts.rehearse_portfolio_sandbox",
        "--backend-image",
        ids["backend"],
        "--frontend-image",
        ids["frontend"],
        "--lifetime-seconds",
        "120",
        cwd=path,
        timeout=480,
    )


def select_release(token: str) -> str | None:
    base = ROOT / "automatic"
    current = base / "current"
    active = current.resolve(strict=True)
    _require(current.is_symlink() and active.parent in (ROOT / "releases", base))
    _require(bool(source.COMMIT.fullmatch(active.name)))
    _require((ROOT / "current").resolve(strict=True) == active)
    _require((active / ".git/HEAD").read_text(encoding="ascii").strip() == active.name)
    report = source.latest_publication(token, active_commit=active.name)
    if report is None:
        return None
    commit = report["source"]["commit"]
    target = base / commit
    _require(bool(source.COMMIT.fullmatch(commit)) and not os.path.lexists(target))
    _require(shutil.disk_usage(base).free >= 4 * 1024**3)
    with tempfile.TemporaryDirectory(dir=base) as tmp:
        path = Path(tmp) / "source"
        _checkout(path, active.name, commit)
        _verify_rollback(active)
        ids = {role: _runtime_id(report["images"][role], pull=True) for role in ROLES}
        _require(_empty())
        _rehearse(path, ids)
        _require(_empty() and not (STATE / "fail-stop").exists())
        (path / PINS).write_text(_pins(ids), encoding="ascii")
        (path / REPORT).write_text(json.dumps(report, sort_keys=True) + "\n", encoding="ascii")
        # Recheck both successful gates and the artifact after the slow host checks.
        _require(source.latest_publication(token, active_commit=active.name) == report)
        _require(current.resolve(strict=True) == active)
        _require(not (STATE / "fail-stop").exists() and _empty())
        link = Path(tmp) / "next"
        link.symlink_to(target, target_is_directory=True)
        path.rename(target)
        # The checkout and both runtime IDs become visible in the same rename.
        try:
            link.replace(current)
        except OSError:
            # Return only our unselected checkout to this attempt's temporary directory.
            if current.resolve(strict=True) == active:
                target.rename(path)
            raise
    return commit


def main() -> int:
    if (STATE / "fail-stop").exists() or not KEY.exists():
        return 0
    try:
        if not _empty():
            # Let the existing supervisor reconcile an interrupted generation first.
            print("Automatic release deferred for supervisor recovery.")
            return 0
        selected = select_release(KEY.read_text(encoding="ascii").strip())
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        print("Automatic release rejected. Check the release and host before retrying.")
        return 0  # The supervisor still owns recovery, readiness and fail-stop.
    if selected:
        print(f"Selected verified release {selected}. Awaiting supervisor readiness.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
