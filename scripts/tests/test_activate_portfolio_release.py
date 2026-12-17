import json
import os
import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import activate_portfolio_release as release
from scripts.tests.test_portfolio_release_source import HEAD, OLD, evidence


def test_optional_drop_in_respects_supervisor_and_uses_per_checkout_pins():
    units = Path(__file__).parents[2] / "deploy/systemd"
    service = (units / "recipe-lab-portfolio-sandbox.service").read_text(encoding="utf-8")
    automatic = (units / "automatic-release.ini").read_text(encoding="utf-8")
    start = service.split("\nExecStart=", 1)[1].split("\nRestart=", 1)[0]
    assert f"ExecStart=\nExecStart={start} --once\n" in automatic
    assert f"EnvironmentFile=/opt/recipe-lab/current/{release.PINS}" in automatic
    assert "Restart=always" in automatic and "RestartPreventExitStatus=" not in automatic
    assert "RestartPreventExitStatus=78" in service and "User=recipe-lab-sandbox" in service
    assert "User=" not in automatic and "ExecStartPre=+" not in automatic


def test_daily_checker_runs_before_each_start_with_a_separate_memory_limit():
    units = Path(__file__).parents[2] / "deploy/systemd"
    name = "recipe-lab-release-check.service"
    checker = (units / name).read_text(encoding="utf-8")
    automatic = (units / "automatic-release.ini").read_text(encoding="utf-8")
    assert f"Wants={name}\n" in automatic and f"After={name}\n" in automatic
    for setting in ("MemoryMax=", "ExecStartPre=", "ReadWritePaths="):
        assert setting not in automatic
    assert "Type=oneshot" in checker and "RemainAfterExit=" not in checker
    assert "RefuseManualStart=yes" in checker and "User=recipe-lab-sandbox" in checker
    assert "MemoryMax=1G" in checker.splitlines() and "MemorySwapMax=0" in checker
    assert "EnvironmentFile=" not in checker
    assert "ReadWritePaths=/opt/recipe-lab/automatic" in checker
    assert (
        "ExecStart=/usr/bin/python3 -I -B "
        "/opt/recipe-lab/tooling/auto/activate_portfolio_release.py" in checker
    )


@pytest.mark.parametrize("store", ["classic", "containerd"])
def test_verified_manifest_resolves_to_local_runtime_id(monkeypatch, store):
    image = evidence()["images"]["backend"]
    config = image["local_image_id"]
    runtime = config if store == "classic" else image["registry_digest"]
    results = ["", runtime]
    if store == "containerd":
        results.append(json.dumps({"config": {"digest": config}}))
    docker = Mock(side_effect=[*results, runtime])
    monkeypatch.setattr(release, "command", docker)
    assert release._runtime_id(image, pull=True) == runtime
    assert docker.call_args_list[0].args == ("docker", "pull", image["reference"])


@pytest.mark.parametrize("invalid", ["config", "runtime", "unknown"])
def test_registry_identity_mismatch_rejected(monkeypatch, invalid):
    image = evidence()["images"]["frontend"]
    digest = image["registry_digest"]
    config = image["local_image_id"]
    monkeypatch.setattr(
        release,
        "command",
        Mock(
            side_effect=[
                "other" if invalid == "unknown" else digest,
                json.dumps({"config": {"digest": "wrong" if invalid == "config" else config}}),
                "wrong" if invalid == "runtime" else digest,
            ]
        ),
    )
    with pytest.raises(ValueError):
        release._runtime_id(image, pull=False)


def test_interrupted_disposal_blocks_activation(monkeypatch, tmp_path):
    key = tmp_path / "key"
    key.touch()
    monkeypatch.setattr(release, "KEY", key)
    monkeypatch.setattr(release, "STATE", tmp_path)
    monkeypatch.setattr(release, "command", Mock(return_value="remaining"))
    select = Mock()
    monkeypatch.setattr(release, "select_release", select)
    assert release.main() == 0
    (tmp_path / "fail-stop").touch()
    assert release.main() == 0
    select.assert_not_called()
    assert release.command.call_count == 1


def test_git_checks_ancestry_and_refuses_host_changes_before_checkout(monkeypatch, tmp_path):
    git = Mock(side_effect=["", HEAD, "", subprocess.CalledProcessError(1, "git")])
    monkeypatch.setattr(release, "command", git)
    with pytest.raises(subprocess.CalledProcessError):
        release._checkout(tmp_path, OLD, HEAD)
    assert git.call_args_list[2].args == ("git", "merge-base", "--is-ancestor", OLD, HEAD)
    assert git.call_args.args[:6] == ("git", "diff", "--quiet", OLD, HEAD, "--")
    assert ":(exclude)scripts" not in git.call_args.args


@pytest.fixture
def installation(monkeypatch, tmp_path):
    base = tmp_path / "automatic"
    base.mkdir()
    old = tmp_path / "releases" / OLD
    (old / ".git").mkdir(parents=True)
    (old / ".git/HEAD").write_text(OLD)
    try:
        (base / "current").symlink_to(old, target_is_directory=True)
        (tmp_path / "current").symlink_to(base / "current", target_is_directory=True)
    except OSError:
        if os.name == "nt":
            pytest.skip("The Linux release runner exercises symlink activation.")
        raise
    report = evidence()
    previous = evidence()
    previous["source"]["commit"] = OLD
    (old / release.REPORT).write_text(json.dumps(previous))
    images = {role: item["local_image_id"] for role, item in report["images"].items()}
    (old / release.PINS).write_text(release._pins(images))
    monkeypatch.setattr(release, "ROOT", tmp_path)
    monkeypatch.setattr(release, "STATE", tmp_path)
    monkeypatch.setattr(release.shutil, "disk_usage", Mock(return_value=Mock(free=10 * 1024**3)))
    monkeypatch.setattr(release.source, "latest_publication", Mock(return_value=report))
    monkeypatch.setattr(release, "_empty", Mock(return_value=True))
    monkeypatch.setattr(release, "_runtime_id", lambda image, **kw: image["local_image_id"])
    monkeypatch.setattr(release, "command", Mock(return_value=""))
    monkeypatch.setattr(release, "_rehearse", Mock())

    def checkout(path, previous, commit):
        assert previous == OLD and commit == HEAD
        (path / ".git").mkdir(parents=True)
        (path / ".git/HEAD").write_text(HEAD)

    monkeypatch.setattr(release, "_checkout", checkout)
    return base, old, report, images


def test_switches_checkout_and_pins_together_after_rehearsal(installation):
    base, old, report, ids = installation
    assert release.select_release("test") == HEAD
    active = (base.parent / "current").resolve()
    assert active == base / HEAD
    assert json.loads((active / release.REPORT).read_text()) == report
    assert (active / release.PINS).read_text() == release._pins(ids)
    assert (old / release.REPORT).is_file()
    assert release.source.latest_publication.call_count == 2
    assert release._rehearse.call_args.args[1] == ids
    assert len([c for c in release.command.call_args_list if c.args[0] == "trivy"]) == 2


@pytest.mark.parametrize("failure", ["stale", "rollback", "rehearsal", "cleanup", "swap", "pins"])
def test_failed_checks_never_switch_the_running_release(installation, monkeypatch, failure):
    base, old, report, _ = installation
    if failure == "stale":
        release.source.latest_publication.side_effect = [report, None]
    elif failure == "rollback":
        release.command.side_effect = subprocess.CalledProcessError(1, "trivy")
    elif failure == "rehearsal":
        release._rehearse.side_effect = subprocess.TimeoutExpired("rehearsal", 480)
    elif failure == "cleanup":
        release._empty.side_effect = [True, False]
    elif failure == "swap":
        monkeypatch.setattr(Path, "replace", Mock(side_effect=OSError))
    else:
        (old / release.PINS).write_text("stale")
    with pytest.raises((OSError, ValueError, subprocess.SubprocessError)):
        release.select_release("test")
    assert (base.parent / "current").resolve() == old
    assert not (base / HEAD).exists()
