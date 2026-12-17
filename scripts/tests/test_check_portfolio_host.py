import json
import subprocess
from uuid import UUID

import pytest

from scripts import check_portfolio_host as probe

GENERATION = UUID("12345678-1234-4123-8123-123456789abc")
PREFIX = f"recipe-lab-sandbox-{GENERATION.hex}"
ADDRESS = "172.18.0.1"
UNKNOWN = "secret-host-setting"


@pytest.fixture
def host(monkeypatch):
    labels = {probe.LABEL: str(GENERATION)}
    containers = {
        role: {
            "Id": str(index) * 64,
            "Name": f"/{PREFIX}-{role}",
            "Config.Labels": labels,
            "Image": f"sha256:{index:064x}",
            "State.Running": True,
            "State.Paused": False,
            "HostConfig.Memory": 768 * 1024**2,
            "HostConfig.MemorySwap": 768 * 1024**2,
            "HostConfig.NanoCpus": 1_000_000_000,
            "HostConfig.PidsLimit": 256,
            "HostConfig.LogConfig.Type": "none",
            "HostConfig.AutoRemove": True,
            "HostConfig.ReadonlyRootfs": role != "db",
            "HostConfig.RestartPolicy.Name": "no",
            "HostConfig.Ulimits": [{"Name": "core", "Soft": 0, "Hard": 0}],
            "HostConfig.Tmpfs": {"/var/lib/postgresql/data": "rw,nosuid,noexec,size=512m"},
            "Mounts": [],
            "NetworkSettings.Networks": {PREFIX: {}},
            "NetworkSettings.Ports": {},
        }
        for index, role in enumerate(probe.ROLES)
    }
    front = containers["frontend"]
    front["NetworkSettings.Networks"][PREFIX + "-ingress"] = {}
    front["NetworkSettings.Ports"]["3000/tcp"] = [{"HostIp": ADDRESS, "HostPort": "3100"}]
    front["Mounts"].append(
        {
            "Type": "bind",
            "Source": f"/run/recipe-lab-sandbox/{PREFIX}-{'a' * 32}.heartbeat",
            "Destination": "/run/recipe-lab-supervisor/heartbeat",
            "RW": False,
        }
    )
    networks = [
        {
            "Id": "a" * 64,
            "Name": PREFIX,
            "Labels": labels,
            "Internal": True,
            "Containers": {item["Id"]: {} for item in containers.values()},
        },
        {
            "Id": "b" * 64,
            "Name": PREFIX + "-ingress",
            "Labels": labels,
            "Internal": False,
            "Containers": {front["Id"]: {}},
        },
    ]

    def fake(args, **options):
        assert options["stderr"] == subprocess.DEVNULL and options["timeout"] <= 10
        if args[0] != "docker":
            return {"swapon": "", "systemctl": "active"}[args[0]]
        entries = {"container": containers.values(), "network": networks}[args[1]]
        if args[2] == "ls":
            return "\n".join(row["Id"] for row in entries)
        assert args[2:4] == ("inspect", "--format")
        assert "Env" not in args[4] and "Health" not in args[4]
        for entry in entries:
            assert entry["Id"] in args and all("{{json ." + key + "}}" in args[4] for key in entry)
        return "\n".join(json.dumps(row) for row in entries)

    monkeypatch.setattr(subprocess, "check_output", fake)
    monkeypatch.setattr(probe, "checkout", lambda: "c" * 40)
    return containers, networks


def run(capsys, status):
    assert probe.main() == int(status != "passed")
    out, err = capsys.readouterr()
    assert not err
    assert all(value not in out for value in (UNKNOWN, PREFIX, ADDRESS, str(GENERATION)))
    result = json.loads(out)
    assert result["status"] == status
    return result


def test_read_only_output_contains_release_ids_and_explicit_limits(host, capsys):
    report = run(capsys, "passed")
    assert report["checkout_commit"] == "c" * 40
    assert report["runtime_image_ids"] == {k: v["Image"] for k, v in host[0].items()}
    assert "aws_backups_and_firewall" in report["unverified"]


def test_unsafe_host_configuration_fails_without_exposing_values(host, capsys):
    services, nets = host
    services["frontend"]["Mounts"][0]["RW"] = True
    services["frontend"]["NetworkSettings.Ports"]["3000/tcp"][0]["HostIp"] = "0.0.0.0"
    services["db"]["HostConfig.Tmpfs"].clear()
    services["db"]["Mounts"] = [{"Type": "volume", "Name": UNKNOWN}]
    services["backend"]["HostConfig.LogConfig.Type"] = UNKNOWN
    services["backend"]["HostConfig.PidsLimit"] = 0
    nets[0]["Containers"][UNKNOWN] = {}
    checks = run(capsys, "incomplete")["checks"]
    assert not checks["frontend_storage"] and not checks["frontend_network"]
    assert not checks["backend_logging_disabled"] and not checks["backend_bounded"]
    services["db"]["HostConfig.Tmpfs"]["/var/lib/postgresql/data"] = "size=512m"
    checks = run(capsys, "failed")["checks"]
    assert not checks["db_storage"] and not checks["dedicated_networks"]


@pytest.mark.parametrize("field", ["Name", "Id", "Image", "Config.Labels"])
def test_unverified_identifiers_cannot_enter_the_report(host, capsys, field):
    host[0]["frontend"][field] = UNKNOWN
    run(capsys, "incomplete")


def test_subprocess_failure_never_returns_raw_diagnostics(capsys, monkeypatch):
    def fail(*args):
        raise subprocess.CalledProcessError(1, UNKNOWN, stderr=UNKNOWN)

    monkeypatch.setattr(probe, "command", fail)
    monkeypatch.setattr(probe, "checkout", lambda: "c" * 40)
    run(capsys, "incomplete")


@pytest.mark.parametrize("folder", ["releases", "automatic"])
def test_only_contained_detached_checkout_is_read(tmp_path, monkeypatch, folder):
    monkeypatch.setattr(probe, "ROOT", tmp_path)
    commit = "f" * 40
    release = tmp_path / folder / commit
    git = release / ".git"
    git.mkdir(parents=True)
    head = git / "HEAD"
    head.write_bytes((commit + "\n").encode())
    current = tmp_path / "current"
    original = type(current).resolve

    def resolve(path, strict=False):
        return target if path == current else original(path, strict=strict)

    monkeypatch.setattr(type(current), "resolve", resolve)
    target = tmp_path / "outside" / commit
    with pytest.raises(ValueError):
        probe.checkout()
    target = release
    assert probe.checkout() == commit
    head.write_bytes(b"ref: refs/heads/main\n")
    with pytest.raises(ValueError):
        probe.checkout()
