#!/usr/bin/env python3
"""Rehearse scheduled and interrupted early resets without retaining visitor artifacts.

Uses already-verified local production images. A temporary loopback TLS proxy
exercises Secure cookies and the actual frontend API proxy; it is not hosting.
"""

from __future__ import annotations

import argparse
import html
import http.client
import ipaddress
import json
import secrets
import signal
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from http.cookiejar import CookieJar
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, HTTPSHandler, ProxyHandler, Request, build_opener
from uuid import uuid4

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from scripts import run_portfolio_sandbox as sandbox
from scripts.rehearse_release import write_sandbox_summary

ORIGIN = "https://127.0.0.1:3443"
CONTACT = "https://example.invalid/portfolio-contact"
FRONTEND_PORT = 3100
TLS_PORT = 3443
ENTRY_NETWORK_LIMIT = 120
HOP_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
        "content-length",
    }
)
PILOT_TABLES = (
    "recommendation_settings",
    "recommendation_exposures",
    "recommendation_dismissals",
)
TABLES = (
    "users",
    "user_sessions",
    "sandbox_visitor_entries",
    "recipe_drafts",
    "recipe_draft_ingredients",
    "recipe_draft_instructions",
    "recipe_lineages",
    "recipes",
    "recipe_versions",
    "recipe_editions",
    "recipe_version_publications",
    "recipe_version_ingredients",
    "recipe_version_instructions",
    "recipe_structural_fingerprints",
    "recipe_duplicate_preflights",
    "recipe_duplicate_candidates",
    "recipe_duplicate_decisions",
    "recipe_saves",
    "recipe_ratings",
    "user_follows",
    "preference_events",
    *PILOT_TABLES,
    "recipe_reports",
    "recipe_moderation_cases",
    "recipe_moderation_audit_events",
    "ingredients",
    "ingredient_catalog_requests",
    "ingredient_catalog_audit_events",
)
PRIVATE_BACKEND_PROBES = frozenset({"/api/health", "/api/readiness"})
FRONTEND_LIFECYCLE_PROBES = {
    "/healthz": (200, b"ok\n"),
    "/readyz": (503, b"unavailable\n"),
}
BACKEND_STATUS_PROBE = """\
import sys
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

request = Request(
    "http://127.0.0.1:8000" + sys.argv[1],
    headers={"Accept": "application/json"},
)
try:
    response = build_opener(ProxyHandler({})).open(request, timeout=5)
except HTTPError as error:
    response = error
with response:
    status = response.status
    response.read()
raise SystemExit(0 if status == int(sys.argv[2]) else 1)
"""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise sandbox.SandboxOperationError(message)


def _require_free_port(port: int) -> None:
    with socket.socket() as listener:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind(("127.0.0.1", port))


class _Proxy(BaseHTTPRequestHandler):
    """One test-only origin; no request or response logging, caching, or forwarding hints."""

    def log_message(self, _format: str, *args: object) -> None:
        pass

    def _forward(self) -> None:
        connection = http.client.HTTPConnection("127.0.0.1", FRONTEND_PORT, timeout=20)
        try:
            body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            headers = {
                name: value
                for name, value in self.headers.items()
                if name.lower() not in HOP_HEADERS and name.lower() != "host"
            }
            headers["Host"] = f"127.0.0.1:{TLS_PORT}"
            connection.request(self.command, self.path, body=body, headers=headers)
            response = connection.getresponse()
            content = response.read()
            self.send_response(response.status)
            for name, value in response.getheaders():
                if name.lower() not in HOP_HEADERS:
                    self.send_header(name, value)
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)
        except (OSError, http.client.HTTPException, ValueError):
            self.send_error(502, "Sandbox listener unavailable")
        finally:
            connection.close()

    do_GET = _forward
    do_POST = _forward
    do_PUT = _forward
    do_PATCH = _forward
    do_DELETE = _forward


class _QuietServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def handle_error(self, request: object, client_address: object) -> None:
        # The normal server traceback can include request context. Keep evidence sanitized.
        pass


@contextmanager
def _https_proxy() -> Iterator[ssl.SSLContext]:
    _require_free_port(FRONTEND_PORT)
    _require_free_port(TLS_PORT)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = datetime.now(UTC)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(hours=2))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    pem = certificate.public_bytes(serialization.Encoding.PEM)
    # Only this short-lived TLS key/certificate reaches disk, never visitor credentials/data.
    # TemporaryDirectory removes the exact directory it creates; no system trust is changed.
    with tempfile.TemporaryDirectory(prefix="recipe-lab-sandbox-tls-") as directory:
        certificate_path = Path(directory) / "certificate.pem"
        key_path = Path(directory) / "key.pem"
        certificate_path.write_bytes(pem)
        key_path.write_bytes(
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(certificate_path, key_path)
        client_context = ssl.create_default_context(cadata=pem.decode("ascii"))
        server = _QuietServer(("127.0.0.1", TLS_PORT), _Proxy)
        try:
            server.socket = context.wrap_socket(server.socket, server_side=True)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                yield client_context
            finally:
                server.shutdown()
                thread.join(timeout=5)
        finally:
            server.server_close()


class Visitor:
    def __init__(self, context: ssl.SSLContext) -> None:
        self.cookies = CookieJar()
        self.entry_key = secrets.token_urlsafe(32)
        self.opener = build_opener(
            ProxyHandler({}), HTTPSHandler(context=context), HTTPCookieProcessor(self.cookies)
        )

    def request(
        self,
        path: str,
        *,
        method: str = "GET",
        body: object = None,
        expected: int | tuple[int, ...] = 200,
        cookie_header: str | None = None,
        action_id: str | None = None,
    ) -> dict:
        require(path.startswith("/api/"), "Only local API routes may be requested.")
        headers = {"Accept": "application/json"}
        if cookie_header is not None:
            headers["Cookie"] = cookie_header
        if method != "GET":
            headers.update(
                {
                    "Origin": ORIGIN,
                    "Content-Type": "application/json",
                    "Idempotency-Key": action_id or str(uuid4()),
                }
            )
            # A replay must carry the original double-submit pair even after jar expiry.
            csrf = (
                SimpleCookie(cookie_header)["recipe_lab_csrf"].value
                if cookie_header is not None
                else next(
                    (cookie.value for cookie in self.cookies if cookie.name == "recipe_lab_csrf"),
                    "",
                )
            )
            headers["X-CSRF-Token"] = csrf
        request = Request(
            ORIGIN + path,
            data=None if method == "GET" else json.dumps(body).encode(),
            headers=headers,
            method=method,
        )
        try:
            response = self.opener.open(request, timeout=25)
        except HTTPError as error:
            response = error
        with response:
            require(
                response.status in (expected if isinstance(expected, tuple) else (expected,)),
                f"An API check failed ({method}, expected {expected}, got {response.status}).",
            )
            data = response.read()
            result = json.loads(data) if data else {}
            if response.status == 200 and isinstance(result, dict):
                require("error" not in result, "An API error was returned with HTTP 200.")
            if response.status == 429:
                wait = response.headers.get("Retry-After", "")
                require(
                    wait.isdecimal()
                    and 1 <= int(wait) <= sandbox.ABUSE_WINDOW_SECONDS
                    and result["error"]["code"] == "rate_limit_exceeded",
                    "The entry throttle did not give a bounded retry time.",
                )
            return result

    def enter(self, generation: sandbox.Generation) -> dict:
        available = self.request("/api/auth/demo")
        require(
            available["enabled"]
            and available["generation_id"] == str(generation.identifier)
            and datetime.fromisoformat(available["expires_at"]) == generation.expires_at,
            "Listener generation or advertised deadline did not match.",
        )
        member = self.request(
            "/api/auth/demo",
            method="POST",
            body={
                "entry_key": self.entry_key,
                "generation_id": str(generation.identifier),
            },
        )
        require(
            member["status"] == "authenticated" and member["temporary"],
            "Demo entry did not create a temporary member.",
        )
        require(
            generation.started_at
            < datetime.fromisoformat(member["expires_at"])
            <= generation.expires_at,
            "Temporary session expiry is outside the generation lifetime.",
        )
        require(
            not any(member["capabilities"].values()),
            "Demo identity unexpectedly has staff capabilities.",
        )
        require(
            all(cookie.secure for cookie in self.cookies),
            "Production demo cookies were not Secure.",
        )
        require(len(list(self.cookies)) == 2, "Demo session cookies were not established.")
        return member

    def verify_frontend_lifecycle_probe(self, path: str) -> None:
        require(path in FRONTEND_LIFECYCLE_PROBES, "The frontend probe path is invalid.")
        expected_status, expected_body = FRONTEND_LIFECYCLE_PROBES[path]
        request = Request(ORIGIN + path, headers={"Accept": "text/plain"})
        try:
            response = self.opener.open(request, timeout=25)
        except HTTPError as error:
            response = error
        with response:
            require(
                response.status == expected_status and response.read(32) == expected_body,
                "A frontend lifecycle check failed.",
            )

    def verify_rendered_seeds(self) -> None:
        recipes = self.request("/api/recipes")
        require(bool(recipes["items"]), "Reviewed seed recipes are missing.")
        with self.opener.open(ORIGIN + "/recipes", timeout=25) as response:
            content = response.read().decode("utf-8")
        require(
            html.escape(recipes["items"][0]["title"]) in content,
            "Rendered browse did not contain a reviewed seed recipe.",
        )


def _database_probe(generation: sandbox.Generation, fields: list[str]) -> dict:
    name = f"{generation.prefix}-db"
    database_id = sandbox._owned_container_identifier(name, generation)
    if database_id is None:
        raise sandbox.SandboxOperationError("Owned database is missing.")
    sql = "BEGIN READ ONLY; SELECT json_build_object(" + ",".join(fields) + "); ROLLBACK;"
    output = sandbox.docker(
        [
            "exec",
            database_id,
            "psql",
            "--no-psqlrc",
            "-U",
            sandbox.DATABASE_USER,
            "-d",
            generation.database_name,
            "-At",
            "-v",
            "ON_ERROR_STOP=1",
            "-c",
            sql,
        ]
    )
    return json.loads(next(line for line in output.splitlines() if line.startswith("{")))


def _database_counts(generation: sandbox.Generation) -> dict:
    fields = [f"'{table}', (SELECT count(*) FROM {table})" for table in TABLES]
    # Compare stable seed identities, publication topology and structural content.
    # Do not include generated timestamps or the per-environment binding.
    fields.append("""
        'seed_fingerprint', (
            SELECT md5(string_agg(
                ROW(v.id, v.title, v.lineage_id, v.parent_version_id, e.recipe_id,
                    e.edition_number, e.relation_kind, p.state,
                    f.algorithm_version, f.digest)::text,
                ',' ORDER BY v.id, f.algorithm_version
            ))
            FROM recipe_versions v
            JOIN recipe_editions e ON e.recipe_version_id = v.id
            JOIN recipe_version_publications p ON p.recipe_version_id = v.id
            JOIN recipe_structural_fingerprints f ON f.recipe_version_id = v.id
        )
    """)
    return _database_probe(generation, fields)


def _verify_database_settings(generation: sandbox.Generation) -> None:
    # Verify effective settings inside PostgreSQL, beyond the Docker arguments.
    expected = {
        "archive_mode": "off",
        "max_wal_senders": "0",
        "max_replication_slots": "0",
        "logging_collector": "off",
        "log_statement": "none",
        "log_min_duration_statement": "-1",
    }
    actual = _database_probe(
        generation, [f"'{name}', current_setting('{name}')" for name in expected]
    )
    require(actual == expected, "Database replication, archival or logging policy changed.")


def _verify_storage(generation: sandbox.Generation) -> None:
    for role in ("db", "backend", "frontend"):
        name = f"{generation.prefix}-{role}"
        require(sandbox._owned_container(name, generation), "An owned container is missing.")
        metadata = json.loads(sandbox.docker(["container", "inspect", name]))[0]
        host = metadata["HostConfig"]
        require(
            host["LogConfig"]["Type"] == "none" and host["RestartPolicy"]["Name"] == "no",
            "A container retains logs or restarts.",
        )
        require(
            host["Memory"] > 0 and host["MemorySwap"] == host["Memory"],
            "A container has unbounded memory or swap.",
        )
        require(
            all(mount["Type"] == "tmpfs" for mount in metadata["Mounts"]),
            "A container has persistent storage.",
        )
        require(host["AutoRemove"], "A container is not automatically discarded.")
        if role != "db":
            require(host["ReadonlyRootfs"], "An application container has a writable image layer.")
        if role != "frontend":
            require(
                not host.get("PortBindings")
                and not any(metadata["NetworkSettings"]["Ports"].values()),
                "An internal service has a host-published port.",
            )
        expected_networks = {generation.prefix}
        if role == "frontend":
            expected_networks.add(f"{generation.prefix}-ingress")
            require(
                metadata["NetworkSettings"]["Ports"].get("3000/tcp")
                == [{"HostIp": "127.0.0.1", "HostPort": str(FRONTEND_PORT)}],
                "The frontend loopback listener is not effectively published.",
            )
        require(
            set(metadata["NetworkSettings"]["Networks"]) == expected_networks,
            "A container is connected outside its intended networks.",
        )
        require(
            host["Memory"] == 768 * 1024 * 1024
            and host["NanoCpus"] == 1_000_000_000
            and host["PidsLimit"] == 256
            and any(
                item["Name"] == "core" and item["Soft"] == item["Hard"] == 0
                for item in host["Ulimits"]
            ),
            "A container is missing the reviewed memory, CPU, process or core dump limits.",
        )
        if role == "db":
            require(
                "size=512m" in host["Tmpfs"][sandbox.DATABASE_PATH].split(","),
                "The database is missing its memory-only storage limit.",
            )
            _verify_database_settings(generation)
    metadata = json.loads(sandbox.docker(["network", "inspect", generation.prefix]))[0]
    require(
        metadata["Internal"]
        and metadata["Labels"].get(sandbox.LABEL) == str(generation.identifier)
        and {item["Name"] for item in metadata["Containers"].values()}
        == {f"{generation.prefix}-{role}" for role in ("db", "backend", "frontend")},
        "Generation network is not private and owned.",
    )
    ingress = json.loads(sandbox.docker(["network", "inspect", f"{generation.prefix}-ingress"]))[0]
    require(
        not ingress["Internal"]
        and ingress["Labels"].get(sandbox.LABEL) == str(generation.identifier)
        and {item["Name"] for item in ingress["Containers"].values()}
        == {f"{generation.prefix}-frontend"},
        "Ingress is not owned and limited to the frontend.",
    )


def _verify_binding(generation: sandbox.Generation) -> None:
    name = f"{generation.prefix}-backend"
    require(sandbox._owned_container(name, generation), "Owned backend is missing.")
    command = [
        "python",
        "-m",
        "app.sandbox",
        "verify",
        "--expected-database-name",
        generation.database_name,
    ]
    for override in (
        f"SANDBOX_GENERATION_ID={uuid4()}",
        f"SANDBOX_EXPIRES_AT={(generation.expires_at + timedelta(minutes=1)).isoformat()}",
    ):
        result = subprocess.run(
            ["docker", "exec", "--env", override, name, *command],
            capture_output=True,
            timeout=30,
            check=False,
        )
        require(
            result.returncode == 1
            and result.stderr.strip() == b"Sandbox generation operation failed."
            and not result.stdout.strip(),
            "Changed binding did not produce the expected application refusal.",
        )
    sandbox.docker(["exec", name, *command])


@dataclass(frozen=True, repr=False)
class Publication:
    """Keep a real, replayable publication request in memory only."""

    draft_id: str
    action_id: str
    body: dict

    def submit(self, visitor: Visitor, expected: int, cookie_header: str | None = None) -> dict:
        return visitor.request(
            f"/api/recipe-drafts/{self.draft_id}/publish",
            method="POST",
            expected=expected,
            body=self.body,
            action_id=self.action_id,
            cookie_header=cookie_header,
        )


@dataclass(frozen=True, repr=False)
class Visit:
    user_id: str
    handle: str
    entry_key: str
    cookie_header: str
    version_id: str
    published: Publication
    pending: Publication
    ingredient_request_id: str


def _prepare_publication(
    visitor: Visitor, document: dict, *, source_version_id: str | None = None
) -> Publication:
    source = (
        {"draft_kind": "adaptation", "source_version_id": source_version_id}
        if source_version_id
        else {"draft_kind": "original"}
    )
    draft = visitor.request("/api/recipe-drafts", method="POST", body=source, expected=201)
    saved = visitor.request(
        f"/api/recipe-drafts/{draft['id']}",
        method="PUT",
        body={"revision": draft["revision"], **document},
    )
    evidence = visitor.request(
        f"/api/recipe-drafts/{draft['id']}/duplicate-preflights",
        method="POST",
        body={"revision": saved["revision"]},
        expected=201,
    )
    return Publication(
        draft_id=draft["id"],
        action_id=str(uuid4()),
        body={
            "revision": saved["revision"],
            "community_rules_accepted": True,
            "content_rights_confirmed": True,
            "duplicate_review": {
                **{
                    key: evidence["acknowledgement"][key]
                    for key in ("preflight_id", "policy_version", "result_digest")
                },
                "decision": None if evidence["classification"] == "distinct" else "continue",
            },
        },
    )


def _populate(generation: sandbox.Generation, context: ssl.SSLContext) -> tuple[Visit, Visit]:
    alice, bob = Visitor(context), Visitor(context)
    a, b = alice.enter(generation), bob.enter(generation)
    require(a["user"]["id"] != b["user"]["id"], "Visitors shared an identity.")
    handle = "rehearsal-" + uuid4().hex[:12]
    alice.request(
        "/api/auth/session/profile",
        method="PATCH",
        body={
            "handle": handle,
            "display_name": "Fictional rehearsal cook",
            "description": "Synthetic reset evidence.",
        },
    )
    ingredients = alice.request("/api/ingredients?q=pecan")["items"]
    ingredient = next(item for item in ingredients if "pecan" in item["canonical_name"].lower())
    unit = next(
        item
        for item in alice.request("/api/measurement-units?semantic=ingredient_amount")["items"]
        if item["key"] == "g"
    )
    action = next(
        item for item in alice.request("/api/cooking-action-types")["items"] if item["key"] == "mix"
    )
    document = {
        "servings": "2",
        "ingredients": [
            {
                "ref": "pecan",
                "selection": {
                    "kind": "catalog",
                    "ingredient_id": ingredient["id"],
                    "display_name": ingredient["canonical_name"],
                },
                "measure": {"kind": "exact", "value": "137", "unit_id": unit["id"]},
            }
        ],
        "instructions": [
            {
                "ref": "mix",
                "text": "Mix the fictional ingredients.",
                "actions": [{"action_type_id": action["id"], "ingredient_refs": ["pecan"]}],
            }
        ],
    }
    original = _prepare_publication(alice, {**document, "title": "Fictional reset recipe"})
    original_id = original.submit(alice, 201)["recipe_version_id"]
    fork = _prepare_publication(
        bob, {**document, "title": "Fictional adaptation"}, source_version_id=original_id
    )
    fork_id = fork.submit(bob, 201)["recipe_version_id"]
    parent = bob.request(f"/api/recipes/{original_id}")
    child = alice.request(f"/api/recipes/{fork_id}")
    require(
        parent["relation_kind"] == "original"
        and child["relation_kind"] == "adaptation"
        and child["parent_version_id"] == original_id
        and child["recipe_id"] != parent["recipe_id"],
        "A linked adaptation was not published.",
    )

    def record_visit(
        visitor: Visitor,
        other: Visitor,
        published: Publication,
        version_id: str,
        other_version: str,
    ) -> Visit:
        user = visitor.request("/api/auth/session")["user"]
        # Reuse the structure so the pending preflight also stores duplicate candidates.
        pending = _prepare_publication(visitor, {**document, "title": "Unpublished reset note"})
        visitor.request(f"/api/recipe-drafts/{pending.draft_id}")
        other.request(f"/api/recipe-drafts/{pending.draft_id}", expected=404)
        visitor.request(f"/api/recipes/{other_version}/save", method="PUT", body={})
        visitor.request(f"/api/recipes/{other_version}/rating", method="PUT", body={"rating": 5})
        visitor.request(
            f"/api/recipes/{other_version}/reports",
            method="POST",
            body={"reason": "other", "details": "Synthetic rehearsal report."},
            expected=201,
        )
        request = visitor.request(
            "/api/ingredient-requests",
            method="POST",
            body={
                "proposed_name": "Fictional rehearsal herb " + uuid4().hex[:8],
                "context": "Synthetic reset evidence.",
            },
            expected=201,
        )
        visitor.request(f"/api/ingredient-requests/{request['id']}")
        visitor.request(f"/api/cooks/{user['handle']}")
        return Visit(
            user_id=user["id"],
            handle=user["handle"],
            entry_key=visitor.entry_key,
            cookie_header="; ".join(f"{cookie.name}={cookie.value}" for cookie in visitor.cookies),
            version_id=version_id,
            published=published,
            pending=pending,
            ingredient_request_id=request["id"],
        )

    bob.request(f"/api/cooks/{handle}/follow", method="PUT", body={})
    return (
        record_visit(alice, bob, original, original_id, fork_id),
        record_visit(bob, alice, fork, fork_id, original_id),
    )


def _verify_populated(baseline: dict, populated: dict) -> None:
    require(
        all(baseline[table] == populated[table] == 0 for table in PILOT_TABLES),
        "The portfolio sandbox retained recommendation pilot data.",
    )
    for table, minimum in {
        "users": 2,
        "user_sessions": 2,
        "sandbox_visitor_entries": 2,
        "recipe_drafts": 4,
        "recipes": 2,
        "recipe_versions": 2,
        "recipe_editions": 2,
        "recipe_version_publications": 2,
        "recipe_structural_fingerprints": 2,
        "recipe_duplicate_preflights": 4,
        "recipe_duplicate_candidates": 2,
        "recipe_duplicate_decisions": 1,
        "recipe_saves": 2,
        "recipe_ratings": 2,
        "preference_events": 5,
        "user_follows": 1,
        "recipe_reports": 2,
        "recipe_moderation_cases": 2,
        "ingredient_catalog_requests": 2,
        "ingredient_catalog_audit_events": 2,
    }.items():
        require(
            populated[table] >= baseline[table] + minimum,
            f"Synthetic domain evidence was not persisted in {table}.",
        )


def _verify_entry_budget(
    generation: sandbox.Generation, context: ssl.SSLContext, visit: Visit
) -> int:
    # Simulate losing the entry response, using the same key and no cookies.
    # Allow one fixed-window rollover during this bounded loopback check.
    retry = Visitor(context)
    original = {name: item.value for name, item in SimpleCookie(visit.cookie_header).items()}
    for attempt in range(2 * ENTRY_NETWORK_LIMIT + 1):
        retry.cookies.clear()
        result = retry.request(
            "/api/auth/demo",
            method="POST",
            body={"entry_key": visit.entry_key, "generation_id": str(generation.identifier)},
            expected=(200, 429),
        )
        if "error" in result:
            require(attempt > 0, "No entry retry succeeded before throttling.")
            break
        require(
            result["user"]["id"] == visit.user_id
            and {cookie.name: cookie.value for cookie in retry.cookies} == original,
            "An entry retry did not return the original visitor and session.",
        )
    else:
        raise sandbox.SandboxOperationError("The entry network limit was not enforced.")
    # Do not read or retain any network identifiers or digests.
    budget = _database_probe(
        generation,
        [
            (
                "'entry', (SELECT json_build_object('attempts', request_count, "
                "'until', extract(epoch FROM expires_at)::bigint) FROM abuse_rate_limit_buckets "
                "WHERE operation = 'account_auth' AND dimension = 'network')"
            )
        ],
    )["entry"]
    require(
        budget["attempts"] == ENTRY_NETWORK_LIMIT + 1,
        "The entry network limit differed from the reviewed configuration.",
    )
    return budget["until"]


def _verify_reset(
    first: sandbox.Generation,
    second: sandbox.Generation,
    context: ssl.SSLContext,
    baseline: dict,
    visits: tuple[Visit, Visit],
) -> None:
    require(
        first.identifier != second.identifier and _database_counts(second) == baseline,
        "The replacement did not match clean reviewed seed state.",
    )
    for visit in visits:
        stale = Visitor(context)
        require(
            stale.request("/api/auth/session", cookie_header=visit.cookie_header)["status"]
            == "anonymous",
            "An old cookie authenticated in the replacement.",
        )
        stale.request(
            f"/api/recipe-drafts/{visit.pending.draft_id}",
            cookie_header=visit.cookie_header,
            expected=401,
        )
        for publication in (visit.published, visit.pending):
            publication.submit(stale, 401, visit.cookie_header)
        retry = stale.request(
            "/api/auth/demo",
            method="POST",
            body={"entry_key": visit.entry_key, "generation_id": str(first.identifier)},
            expected=409,
        )
        require(retry["error"]["code"] == "demo_generation_changed", "Stale entry was not refused.")
        stale.request(f"/api/recipes/{visit.version_id}", expected=404)
        stale.request(f"/api/cooks/{visit.handle}", expected=404)

    require(_database_counts(second) == baseline, "Stale requests changed the replacement.")
    fresh = Visitor(context)
    member = fresh.enter(second)
    require(
        all(member["user"]["id"] != visit.user_id for visit in visits),
        "The replacement reused a visitor identity.",
    )
    for visit in visits:
        fresh.request(f"/api/recipe-drafts/{visit.pending.draft_id}", expected=404)
        fresh.request(f"/api/ingredient-requests/{visit.ingredient_request_id}", expected=404)
        for publication in (visit.published, visit.pending):
            publication.submit(fresh, 404)
    fresh.verify_rendered_seeds()


def _verify_private_backend_status(
    generation: sandbox.Generation, path: str, expected: int
) -> None:
    require(path in PRIVATE_BACKEND_PROBES, "The private backend probe path is invalid.")
    name = f"{generation.prefix}-backend"
    require(sandbox._owned_container(name, generation), "Owned backend is missing.")
    sandbox.docker(
        [
            "exec",
            name,
            "python",
            "-c",
            BACKEND_STATUS_PROBE,
            path,
            str(expected),
        ]
    )


def _deadline(generation: sandbox.Generation, visitor: Visitor) -> None:
    # No supervisor main loop/process is running: only the in-container guard owns expiry.
    while datetime.now(UTC) < generation.expires_at + timedelta(seconds=3):
        time.sleep(
            min(
                5,
                max(
                    0.1,
                    (
                        generation.expires_at + timedelta(seconds=3) - datetime.now(UTC)
                    ).total_seconds(),
                ),
            )
        )
    for _ in range(10):
        if not sandbox._owned_container(f"{generation.prefix}-db", generation):
            break
        time.sleep(1)
    require(
        not sandbox._owned_container(f"{generation.prefix}-db", generation),
        "Database survived its independent deadline.",
    )
    visitor.request("/api/recipes", expected=503)
    visitor.request("/api/readiness", expected=404)
    visitor.request("/api/health", expected=404)
    visitor.verify_frontend_lifecycle_probe("/readyz")
    visitor.verify_frontend_lifecycle_probe("/healthz")
    # The frontend deliberately hides backend-only health routes with a 404.
    # Probe them inside the owned backend container without publishing another port.
    _verify_private_backend_status(generation, "/api/readiness", 503)
    _verify_private_backend_status(generation, "/api/health", 200)


def _removed(generation: sandbox.Generation) -> None:
    for kind in ("container", "network", "volume"):
        args = [kind, "ls", "--quiet", "--filter", f"label={sandbox.LABEL}={generation.identifier}"]
        if kind == "container":
            args.append("--all")
        require(not sandbox.docker(args), f"Generation {kind} resources remain after cleanup.")


def _rehearse_interrupted_reset(generation: sandbox.Generation) -> None:
    # Interrupt cleanup just after withdrawing the listener. Resume with the
    # exact generation we created, never a host-wide sweep of labeled resources.
    frontend = f"{generation.prefix}-frontend"
    database = f"{generation.prefix}-db"
    require(sandbox._owned_container(frontend, generation), "The listener was already missing.")
    sandbox._remove_owned_resource("container", frontend, generation)
    require(
        not sandbox._owned_container(frontend, generation)
        and sandbox._owned_container(database, generation),
        "The interrupted reset did not leave the expected isolated database.",
    )
    _verify_private_backend_status(generation, "/api/readiness", 200)
    sandbox.destroy_generation(generation)
    _removed(generation)
    require(datetime.now(UTC) < generation.expires_at, "Early disposal missed its deadline.")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend-image", required=True)
    parser.add_argument("--frontend-image", required=True)
    parser.add_argument("--lifetime-seconds", type=int, default=240)
    parser.add_argument("--summary", type=Path)
    arguments = parser.parse_args(argv)
    if not 120 <= arguments.lifetime_seconds <= 900:
        parser.error("Use a rehearsal lifetime of 120–900 seconds.")
    generations: list[sandbox.Generation] = []

    def stop_rehearsal(_signum: int, _frame: object) -> None:
        raise KeyboardInterrupt

    previous_sigterm = signal.signal(signal.SIGTERM, stop_rehearsal)

    def start() -> sandbox.Generation:
        now = datetime.now(UTC)
        generation = sandbox.Generation(
            uuid4(), now, now + timedelta(seconds=arguments.lifetime_seconds)
        )
        generations.append(generation)
        sandbox.start_generation(
            generation,
            backend_image=arguments.backend_image,
            frontend_image=arguments.frontend_image,
            origin=ORIGIN,
            contact_url=CONTACT,
            port=FRONTEND_PORT,
        )
        _verify_storage(generation)
        return generation

    result = 0
    try:
        with _https_proxy() as context:
            first = start()
            baseline = _database_counts(first)
            require(
                baseline["recipe_versions"] > 0 and baseline["user_sessions"] == 0,
                "Reviewed seeds or clean startup check failed.",
            )
            Visitor(context).verify_rendered_seeds()
            _verify_binding(first)
            visits = _populate(first, context)
            populated = _database_counts(first)
            _verify_populated(baseline, populated)
            budget_end = _verify_entry_budget(first, context, visits[0])
            require(_database_counts(first) == populated, "Entry retries changed visitor records.")
            print(
                "PASS: Secure cookies, visitor workflows, bounded storage and entry throttling.",
                flush=True,
            )
            _deadline(first, Visitor(context))
            print(
                "PASS: database self-deadline removed storage without a host supervisor; "
                "API failed closed.",
                flush=True,
            )
            sandbox.destroy_generation(first)
            _removed(first)
            # Follow the supervisor's restart rule even if the throttled
            # window elapsed during the independent expiry check.
            sandbox._wait_for_fresh_abuse_window()
            require(time.time() >= budget_end, "A previous entry allowance still applies.")
            second = start()
            _verify_reset(first, second, context, baseline, visits)
            print(
                "PASS: clean seeds and fresh entry after expiry, old sessions and writes refused.",
                flush=True,
            )
            active_visits = _populate(second, context)
            _verify_populated(baseline, _database_counts(second))
            _rehearse_interrupted_reset(second)
            sandbox._wait_for_fresh_abuse_window()
            third = start()
            _verify_reset(second, third, context, baseline, active_visits)
            require(
                datetime.now(UTC) < second.expires_at,
                "The early-reset checks ran after the old credentials expired.",
            )
            print(
                "PASS: interrupted early reset resumed and the replacement refused old visits.",
                flush=True,
            )
    except sandbox.SandboxOperationError as error:
        print(f"FAIL: {error}", file=sys.stderr)
        result = 1
    except (Exception, KeyboardInterrupt) as error:
        print(
            f"FAIL: sandbox rehearsal did not finish ({type(error).__name__}); "
            "no visitor diagnostics were retained.",
            file=sys.stderr,
        )
        result = 1
    finally:
        cleanup_failed = False
        for generation in reversed(generations):
            try:
                sandbox.destroy_generation(generation)
                _removed(generation)
            except Exception:
                cleanup_failed = True
        if cleanup_failed:
            print(
                "FAIL: owned resource cleanup needs inspection; no further generation was started.",
                file=sys.stderr,
            )
            result = 1
        signal.signal(signal.SIGTERM, previous_sigterm)
    if result == 0:
        if arguments.summary is not None:
            try:
                write_sandbox_summary(
                    arguments.summary,
                    backend_image=arguments.backend_image,
                    frontend_image=arguments.frontend_image,
                    lifetime_seconds=arguments.lifetime_seconds,
                )
            except (OSError, RuntimeError):
                print("FAIL: sandbox evidence could not be recorded.", file=sys.stderr)
                return 1
        print(
            "PASS: all rehearsal containers, networks, and temporary TLS files removed.", flush=True
        )
    return result


if __name__ == "__main__":
    raise SystemExit(main())
