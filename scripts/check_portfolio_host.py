#!/usr/bin/env python3
"""Read-only EC2 snapshot. Run the operator-owned copy as the sandbox service user."""

import json
import re
import subprocess
from datetime import UTC, datetime
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path
from uuid import UUID

LABEL = "org.recipe-lab.portfolio-generation"
ROLES = ("backend", "frontend", "db")
PRIVATE = tuple(map(IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
ROOT = Path("/opt/recipe-lab")
FIELDS = (
    "Id Name Image Config.Labels State.Running State.Paused Mounts "
    "HostConfig.Memory HostConfig.MemorySwap HostConfig.NanoCpus HostConfig.PidsLimit "
    "HostConfig.Ulimits HostConfig.LogConfig.Type HostConfig.AutoRemove "
    "HostConfig.RestartPolicy.Name HostConfig.ReadonlyRootfs HostConfig.Tmpfs "
    "NetworkSettings.Networks NetworkSettings.Ports"
)


def command(*args):
    return subprocess.check_output(
        args,
        stdin=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=10,
        env={
            "PATH": "/usr/sbin:/usr/bin:/sbin:/bin",
            "DOCKER_HOST": "unix:///var/run/docker.sock",
        },
        encoding="utf-8",
    ).strip()


def inspect(kind, ids, fields):
    # Never request container environments, command lines or health logs.
    template = "{" + ",".join('"' + key + '":{{json .' + key + "}}" for key in fields.split()) + "}"
    lines = command("docker", kind, "inspect", "--format", template, *ids).splitlines()
    if len(lines) != len(ids):
        raise ValueError
    records = [json.loads(line) for line in lines]
    if {record["Id"] for record in records} != set(ids):
        raise ValueError
    return records


def inventory(kind, count):
    ids = command(
        "docker",
        kind,
        "ls",
        "--quiet",
        "--no-trunc",
        *(["--all"] if kind == "container" else []),
        "--filter",
        "label=" + LABEL,
    ).split()
    if len(set(ids)) != count or not all(re.fullmatch("[0-9a-f]{64}", i) for i in ids):
        raise ValueError
    return sorted(set(ids))


def check_storage(role, item, prefix):
    mounts = [m for m in item["Mounts"] if m["Type"] != "tmpfs"]
    if role == "db":
        options = item["HostConfig.Tmpfs"]["/var/lib/postgresql/data"].split(",")
        return not mounts and "size=512m" in options
    if not item["HostConfig.ReadonlyRootfs"]:
        return False
    if role == "backend":
        return not mounts
    return (
        len(mounts) == 1
        and mounts[0]["Type"] == "bind"
        and mounts[0]["RW"] is False
        and mounts[0]["Destination"] == "/run/recipe-lab-supervisor/heartbeat"
        and bool(
            re.fullmatch(
                rf"/run/recipe-lab-sandbox/{prefix}-[0-9a-f]{{32}}\.heartbeat", mounts[0]["Source"]
            )
        )
    )


def private_listener(ports):
    if set(ports) != {"3000/tcp"} or len(ports["3000/tcp"]) != 1:
        return False
    port = ports["3000/tcp"][0]
    host = IPv4Address(port["HostIp"])
    return port["HostPort"] == "3100" and any(host in block for block in PRIVATE)


def checkout():
    # The deployment uses detached checkouts. Avoid executing Git in another user's tree.
    release = (ROOT / "current").resolve(strict=True)
    if release.parent not in {ROOT / "releases", ROOT / "automatic"} or not re.fullmatch(
        "[0-9a-f]{40}", release.name
    ):
        raise ValueError
    head = release / ".git" / "HEAD"
    if head.resolve(strict=True) != head or not head.is_file():
        raise ValueError
    with head.open("rb") as stream:
        if stream.read(43) not in {
            release.name.encode("ascii"),
            (release.name + "\n").encode("ascii"),
        }:
            raise ValueError
    return release.name


def snapshot(report):
    report["checkout_commit"] = checkout()
    checks = report["checks"]
    unit = "recipe-lab-portfolio-sandbox.service"
    checks["unit_active"] = (
        command("systemctl", "show", unit, "-p", "ActiveState", "--value") == "active"
    )
    checks["swap_off"] = not command("swapon", "--show=NAME", "--noheadings")
    containers = inventory("container", 3)
    networks = inventory("network", 2)
    items = inspect("container", containers, FIELDS)
    label = items[0]["Config.Labels"][LABEL]
    prefix = f"recipe-lab-sandbox-{UUID(label).hex}"
    ingress = prefix + "-ingress"
    roles = {f"/{prefix}-{role}": role for role in ROLES}
    if {item["Name"] for item in items} != set(roles):
        raise ValueError
    for item in items:
        role = roles[item["Name"]]
        if item["Config.Labels"][LABEL] != label or not re.fullmatch(
            "sha256:[0-9a-f]{64}", item["Image"]
        ):
            raise ValueError
        report["runtime_image_ids"][role] = item["Image"]
        checks[role + "_running"] = item["State.Running"] is True and not item["State.Paused"]
        checks[role + "_storage"] = check_storage(role, item, prefix)
        checks[role + "_logging_disabled"] = item["HostConfig.LogConfig.Type"] == "none"
        checks[role + "_bounded"] = (
            item["HostConfig.Memory"] == item["HostConfig.MemorySwap"] == 768 * 1024**2
            and item["HostConfig.NanoCpus"] == 1_000_000_000
            and item["HostConfig.PidsLimit"] == 256
            and item["HostConfig.AutoRemove"] is True
            and item["HostConfig.RestartPolicy.Name"] == "no"
            and any(
                u["Name"] == "core" and u["Hard"] == u["Soft"] == 0
                for u in item["HostConfig.Ulimits"]
            )
        )
        ports = {k: v for k, v in item["NetworkSettings.Ports"].items() if v}
        expected = {prefix, ingress} if role == "frontend" else {prefix}
        checks[role + "_network"] = set(item["NetworkSettings.Networks"]) == expected and (
            private_listener(ports) if role == "frontend" else not ports
        )
    nets = inspect("network", networks, "Id Name Labels Internal Containers")
    frontend = {item["Id"] for item in items if roles[item["Name"]] == "frontend"}
    checks["dedicated_networks"] = {n["Name"] for n in nets} == {prefix, ingress} and all(
        n["Labels"][LABEL] == label
        and n["Internal"] == (n["Name"] == prefix)
        and set(n["Containers"]) == (set(containers) if n["Name"] == prefix else frontend)
        for n in nets
    )
    checks["stable_inventory"] = (
        inventory("container", 3) == containers
        and inventory("network", 2) == networks
        and checkout() == report["checkout_commit"]
    )


def main():
    report = {
        "observed_at": datetime.now(UTC).isoformat(),
        "scope": "read_only_host_snapshot",
        "checks": {},
        "runtime_image_ids": {},
        "unverified": [
            "release_binding",
            "aws_backups_and_firewall",
            "proxy_and_cdn",
            "heartbeat_freshness",
            "capacity_and_alerts",
            "disposal_and_recovery",
            "visitor_and_screen_reader_checks",
        ],
    }
    try:
        snapshot(report)
        report["status"] = "passed" if all(report["checks"].values()) else "failed"
    except (
        OSError,
        subprocess.SubprocessError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        RuntimeError,
    ):
        report["status"] = "incomplete"
    print(json.dumps(report, sort_keys=True))
    return int(report["status"] != "passed")


if __name__ == "__main__":
    raise SystemExit(main())
