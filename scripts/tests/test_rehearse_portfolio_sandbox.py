import io
import json
import ssl
import unittest
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, call, patch
from uuid import uuid4

from scripts import rehearse_portfolio_sandbox as rehearsal
from scripts import run_portfolio_sandbox as sandbox


class RehearsalTests(unittest.TestCase):
    def setUp(self) -> None:
        now = datetime.now(UTC)
        self.generation = sandbox.Generation(uuid4(), now, now + timedelta(minutes=3))
        self.arguments = [
            "--backend-image",
            "sha256:" + "a" * 64,
            "--frontend-image",
            "sha256:" + "b" * 64,
        ]

    def test_http_failure_does_not_expose_path_body_or_cookie(self) -> None:
        response = MagicMock()
        response.__enter__.return_value = response
        response.status = 403
        opener = MagicMock()
        opener.open.return_value = response
        with patch.object(rehearsal, "build_opener", return_value=opener):
            visitor = rehearsal.Visitor(ssl.create_default_context())
        with self.assertRaises(sandbox.SandboxOperationError) as error:
            visitor.request("/api/private-secret-id", method="POST", body={"private": "secret"})
        self.assertNotIn("secret", str(error.exception))
        self.assertIn("expected 200, got 403", str(error.exception))

    def test_old_cookie_is_explicitly_replayed_even_after_cookie_jar_expiry(self) -> None:
        response = MagicMock()
        response.__enter__.return_value = response
        response.status = 200
        response.read.return_value = b'{"status":"anonymous"}'
        opener = MagicMock()
        opener.open.return_value = response
        with patch.object(rehearsal, "build_opener", return_value=opener):
            visitor = rehearsal.Visitor(ssl.create_default_context())
        visitor.request("/api/auth/session", cookie_header="recipe_lab_session=old-test-cookie")
        request = opener.open.call_args.args[0]
        self.assertEqual(request.headers["Cookie"], "recipe_lab_session=old-test-cookie")
        self.assertEqual(request.full_url, rehearsal.ORIGIN + "/api/auth/session")

    def test_advertised_deadline_and_member_session_cannot_outlive_generation(self) -> None:
        expires = self.generation.expires_at
        late = expires + timedelta(seconds=1)
        for advertised, issued in ((late, expires), (expires, late)):
            with self.subTest(advertised=advertised, issued=issued):
                visitor = rehearsal.Visitor(ssl.create_default_context())
                responses = [
                    {
                        "enabled": True,
                        "generation_id": str(self.generation.identifier),
                        "expires_at": advertised.isoformat(),
                    },
                    {
                        "status": "authenticated",
                        "temporary": True,
                        "expires_at": issued.isoformat(),
                    },
                ]
                with (
                    patch.object(visitor, "request", side_effect=responses),
                    self.assertRaisesRegex(sandbox.SandboxOperationError, "deadline|expiry"),
                ):
                    visitor.enter(self.generation)

    def test_replayed_publication_keeps_original_body_action_and_csrf_after_jar_expiry(
        self,
    ) -> None:
        response = MagicMock()
        response.__enter__.return_value = response
        response.status = 401
        response.read.return_value = b"{}"
        opener = MagicMock()
        opener.open.return_value = response
        with patch.object(rehearsal, "build_opener", return_value=opener):
            visitor = rehearsal.Visitor(ssl.create_default_context())
        publication = rehearsal.Publication("draft", str(uuid4()), {"revision": 3})
        stale_cookie = "recipe_lab_session=expired-session; recipe_lab_csrf=expired-token"
        publication.submit(visitor, 401, stale_cookie)
        request = opener.open.call_args.args[0]
        self.assertEqual(request.full_url, rehearsal.ORIGIN + "/api/recipe-drafts/draft/publish")
        self.assertEqual(request.headers["Cookie"], stale_cookie)
        self.assertEqual(request.headers["X-csrf-token"], "expired-token")
        self.assertEqual(request.headers["Idempotency-key"], publication.action_id)
        self.assertEqual(json.loads(request.data), publication.body)

    def test_frontend_lifecycle_probe_checks_exact_status_and_body(self) -> None:
        response = MagicMock()
        response.__enter__.return_value = response
        response.status = 503
        response.read.return_value = b"unavailable\n"
        opener = MagicMock()
        opener.open.return_value = response
        with patch.object(rehearsal, "build_opener", return_value=opener):
            visitor = rehearsal.Visitor(ssl.create_default_context())
        visitor.verify_frontend_lifecycle_probe("/readyz")
        request = opener.open.call_args.args[0]
        self.assertEqual(request.full_url, rehearsal.ORIGIN + "/readyz")

    def test_entry_limit_requires_an_explicit_throttle_and_bounded_retry_header(self) -> None:
        response = MagicMock()
        response.__enter__.return_value = response
        response.status = 429
        visitor = rehearsal.Visitor(ssl.create_default_context())
        with patch.object(visitor.opener, "open", return_value=response):
            for delay, code in (
                ("", "rate_limit_exceeded"),
                ("61", "rate_limit_exceeded"),
                ("5", "demo_capacity_reached"),
            ):
                response.headers = {"Retry-After": delay}
                response.read.return_value = json.dumps({"error": {"code": code}}).encode()
                with (
                    self.subTest(delay=delay, code=code),
                    self.assertRaisesRegex(sandbox.SandboxOperationError, "bounded retry"),
                ):
                    visitor.request("/api/auth/demo", method="POST", expected=(200, 429))

            response.status = 200
            response.headers = {"Retry-After": "5"}
            response.read.return_value = b'{"error":{"code":"rate_limit_exceeded"}}'
            with self.assertRaisesRegex(sandbox.SandboxOperationError, "HTTP 200"):
                visitor.request("/api/auth/demo", method="POST", expected=(200, 429))

    def test_throttle_uses_lost_response_retries_and_checks_the_real_counter(self) -> None:
        visit = SimpleNamespace(user_id="old", entry_key="key", cookie_header="session=original")
        with (
            patch.object(rehearsal, "Visitor") as visitor,
            patch.object(rehearsal, "_database_probe") as probe,
        ):
            retry = visitor.return_value
            retry.cookies.__iter__.return_value = [
                SimpleNamespace(name="session", value="original")
            ]
            for count in (1, rehearsal.ENTRY_NETWORK_LIMIT + 1):
                retry.request.side_effect = [
                    {"user": {"id": "old"}},
                    {"error": {"code": "rate_limit_exceeded"}},
                ]
                probe.return_value = {"entry": {"attempts": count, "until": 60}}
                if count == 1:
                    with self.assertRaisesRegex(sandbox.SandboxOperationError, "network limit"):
                        rehearsal._verify_entry_budget(self.generation, MagicMock(), visit)
                else:
                    self.assertEqual(
                        rehearsal._verify_entry_budget(self.generation, MagicMock(), visit), 60
                    )
            self.assertEqual(retry.cookies.clear.call_count, 4)
            for request in retry.request.call_args_list:
                self.assertEqual(request.kwargs["body"]["entry_key"], visit.entry_key)
            retry.request.side_effect = [{"user": {"id": "other"}}]
            with self.assertRaisesRegex(sandbox.SandboxOperationError, "original visitor"):
                rehearsal._verify_entry_budget(self.generation, MagicMock(), visit)

    def test_entry_limit_probe_is_bounded_when_protection_is_absent(self) -> None:
        visit = SimpleNamespace(user_id="old", entry_key="key", cookie_header="session=original")
        with patch.object(rehearsal, "Visitor") as visitor:
            retry = visitor.return_value
            retry.cookies.__iter__.return_value = [
                SimpleNamespace(name="session", value="original")
            ]
            retry.request.return_value = {"user": {"id": "old"}}
            with self.assertRaisesRegex(sandbox.SandboxOperationError, "not enforced"):
                rehearsal._verify_entry_budget(self.generation, MagicMock(), visit)
            self.assertEqual(retry.request.call_count, 2 * rehearsal.ENTRY_NETWORK_LIMIT + 1)

    def test_frontend_lifecycle_probe_rejects_other_paths(self) -> None:
        opener = MagicMock()
        with patch.object(rehearsal, "build_opener", return_value=opener):
            visitor = rehearsal.Visitor(ssl.create_default_context())
        with self.assertRaises(sandbox.SandboxOperationError):
            visitor.verify_frontend_lifecycle_probe("/api/health")
        opener.open.assert_not_called()

    def test_frontend_lifecycle_probe_requires_exact_status_and_body(self) -> None:
        for status, body in ((200, b"unavailable\n"), (503, b"ready\n")):
            with self.subTest(status=status, body=body):
                response = MagicMock()
                response.__enter__.return_value = response
                response.status = status
                response.read.return_value = body
                opener = MagicMock()
                opener.open.return_value = response
                with patch.object(rehearsal, "build_opener", return_value=opener):
                    visitor = rehearsal.Visitor(ssl.create_default_context())
                with self.assertRaises(sandbox.SandboxOperationError):
                    visitor.verify_frontend_lifecycle_probe("/readyz")

    def test_database_attestation_is_read_only_and_checks_exact_owner_first(self) -> None:
        with (
            patch.object(sandbox, "_owned_container_identifier", return_value="db-id") as owned,
            patch.object(sandbox, "docker", return_value='BEGIN\n{"users":2}\nROLLBACK') as docker,
        ):
            result = rehearsal._database_counts(self.generation)
        owned.assert_called_once_with(f"{self.generation.prefix}-db", self.generation)
        self.assertEqual(result, {"users": 2})
        command = docker.call_args.args[0]
        self.assertEqual(command[:3], ["exec", "db-id", "psql"])
        self.assertIn(self.generation.database_name, command)
        self.assertTrue(command[-1].startswith("BEGIN READ ONLY;"))
        self.assertTrue(command[-1].endswith("ROLLBACK;"))
        for table in rehearsal.TABLES:
            self.assertIn(f"SELECT count(*) FROM {table}", command[-1])
        self.assertIn("f.digest", command[-1])
        self.assertIn("e.relation_kind", command[-1])
        self.assertIn("p.state", command[-1])

    def test_database_attestation_refuses_unowned_container(self) -> None:
        with (
            patch.object(sandbox, "_owned_container_identifier", return_value=None),
            patch.object(sandbox, "docker") as docker,
        ):
            with self.assertRaises(sandbox.SandboxOperationError):
                rehearsal._database_counts(self.generation)
        docker.assert_not_called()

    def test_database_configuration_rejects_retained_copies(self) -> None:
        settings = {
            "archive_mode": "off",
            "max_wal_senders": "0",
            "max_replication_slots": "0",
            "logging_collector": "off",
            "log_statement": "none",
            "log_min_duration_statement": "-1",
        }
        with patch.object(rehearsal, "_database_probe", return_value=settings) as probe:
            rehearsal._verify_database_settings(self.generation)
            for name in settings:
                self.assertIn(f"current_setting('{name}')", " ".join(probe.call_args.args[1]))
                probe.return_value = {**settings, name: "unexpected"}
                with self.subTest(name=name), self.assertRaises(sandbox.SandboxOperationError):
                    rehearsal._verify_database_settings(self.generation)

    def test_private_backend_probe_uses_only_owned_internal_health_routes(self) -> None:
        with (
            patch.object(sandbox, "_owned_container", return_value=True) as owned,
            patch.object(sandbox, "docker") as docker,
        ):
            rehearsal._verify_private_backend_status(self.generation, "/api/readiness", 503)
        name = f"{self.generation.prefix}-backend"
        owned.assert_called_once_with(name, self.generation)
        command = docker.call_args.args[0]
        self.assertEqual(command[:3], ["exec", name, "python"])
        self.assertEqual(command[-2:], ["/api/readiness", "503"])
        self.assertIn("ProxyHandler({})", command[-3])

    def test_private_backend_probe_refuses_unowned_or_public_paths(self) -> None:
        with (
            patch.object(sandbox, "_owned_container", return_value=False),
            patch.object(sandbox, "docker") as docker,
        ):
            with self.assertRaises(sandbox.SandboxOperationError):
                rehearsal._verify_private_backend_status(self.generation, "/api/readiness", 503)
        docker.assert_not_called()
        with (
            patch.object(sandbox, "_owned_container", return_value=True),
            patch.object(sandbox, "docker") as docker,
        ):
            with self.assertRaises(sandbox.SandboxOperationError):
                rehearsal._verify_private_backend_status(self.generation, "/api/recipes", 503)
        docker.assert_not_called()

    def test_deadline_keeps_health_routes_private(self) -> None:
        expired = sandbox.Generation(
            self.generation.identifier,
            self.generation.started_at,
            datetime.now(UTC) - timedelta(seconds=4),
        )
        visitor = MagicMock()
        with (
            patch.object(sandbox, "_owned_container", return_value=False),
            patch.object(rehearsal, "_verify_private_backend_status") as private_probe,
        ):
            rehearsal._deadline(expired, visitor)
        self.assertEqual(
            [item.args for item in visitor.request.call_args_list],
            [
                ("/api/recipes",),
                ("/api/readiness",),
                ("/api/health",),
            ],
        )
        self.assertEqual(
            [item.kwargs for item in visitor.request.call_args_list],
            [{"expected": 503}, {"expected": 404}, {"expected": 404}],
        )
        self.assertEqual(
            [item.args for item in visitor.verify_frontend_lifecycle_probe.call_args_list],
            [("/readyz",), ("/healthz",)],
        )
        self.assertEqual(
            [item.args for item in private_probe.call_args_list],
            [
                (expired, "/api/readiness", 503),
                (expired, "/api/health", 200),
            ],
        )

    def test_binding_checks_changed_id_and_deadline_then_original(self) -> None:
        with (
            patch.object(sandbox, "_owned_container", return_value=True),
            patch.object(
                rehearsal.subprocess,
                "run",
                return_value=SimpleNamespace(
                    returncode=1, stderr=b"Sandbox generation operation failed.\n", stdout=b""
                ),
            ) as run,
            patch.object(sandbox, "docker") as docker,
        ):
            rehearsal._verify_binding(self.generation)
        self.assertEqual(run.call_count, 2)
        overrides = [call.args[0][3] for call in run.call_args_list]
        self.assertTrue(overrides[0].startswith("SANDBOX_GENERATION_ID="))
        self.assertTrue(overrides[1].startswith("SANDBOX_EXPIRES_AT="))
        docker.assert_called_once()
        self.assertNotIn("--env", docker.call_args.args[0])

    def test_docker_failure_does_not_count_as_binding_policy_refusal(self) -> None:
        with (
            patch.object(sandbox, "_owned_container", return_value=True),
            patch.object(
                rehearsal.subprocess,
                "run",
                return_value=SimpleNamespace(
                    returncode=1, stderr=b"daemon unavailable", stdout=b""
                ),
            ),
            patch.object(sandbox, "docker") as docker,
        ):
            with self.assertRaises(sandbox.SandboxOperationError):
                rehearsal._verify_binding(self.generation)
        docker.assert_not_called()

    def test_storage_rejects_a_persistent_mount(self) -> None:
        metadata = [
            {
                "HostConfig": {
                    "LogConfig": {"Type": "none"},
                    "RestartPolicy": {"Name": "no"},
                    "Memory": 100,
                    "MemorySwap": 100,
                },
                "Mounts": [{"Type": "volume"}],
            }
        ]
        with (
            patch.object(sandbox, "_owned_container", return_value=True),
            patch.object(sandbox, "docker", return_value=json.dumps(metadata)),
        ):
            with self.assertRaises(sandbox.SandboxOperationError) as error:
                rehearsal._verify_storage(self.generation)
        self.assertIn("persistent storage", str(error.exception))

    def test_database_may_not_join_public_ingress(self) -> None:
        metadata = [
            {
                "HostConfig": {
                    "LogConfig": {"Type": "none"},
                    "RestartPolicy": {"Name": "no"},
                    "Memory": 100,
                    "MemorySwap": 100,
                    "AutoRemove": True,
                    "PortBindings": {},
                },
                "Mounts": [{"Type": "tmpfs"}],
                "NetworkSettings": {
                    "Ports": {},
                    "Networks": {
                        self.generation.prefix: {},
                        f"{self.generation.prefix}-ingress": {},
                    },
                },
            }
        ]
        with (
            patch.object(sandbox, "_owned_container", return_value=True),
            patch.object(sandbox, "docker", return_value=json.dumps(metadata)),
        ):
            with self.assertRaises(sandbox.SandboxOperationError) as error:
                rehearsal._verify_storage(self.generation)
        self.assertIn("outside its intended networks", str(error.exception))

    def test_interrupted_reset_removes_only_the_exact_listener_before_resuming(self) -> None:
        with (
            patch.object(sandbox, "_owned_container", side_effect=[True, False, True]),
            patch.object(sandbox, "_remove_owned_resource") as remove,
            patch.object(rehearsal, "_verify_private_backend_status") as backend,
            patch.object(sandbox, "destroy_generation") as destroy,
            patch.object(rehearsal, "_removed") as removed,
            patch.object(sandbox, "reconcile_orphaned_generations") as sweep,
        ):
            rehearsal._rehearse_interrupted_reset(self.generation)
        remove.assert_called_once_with(
            "container", f"{self.generation.prefix}-frontend", self.generation
        )
        backend.assert_called_once_with(self.generation, "/api/readiness", 200)
        destroy.assert_called_once_with(self.generation)
        removed.assert_called_once_with(self.generation)
        sweep.assert_not_called()

    def test_disposal_queries_only_this_generation_and_rejects_leftover_volumes(self) -> None:
        with patch.object(sandbox, "docker", side_effect=["", "", "volume"]) as docker:
            with self.assertRaisesRegex(sandbox.SandboxOperationError, "volume"):
                rehearsal._removed(self.generation)
        for query in docker.call_args_list:
            self.assertIn(f"label={sandbox.LABEL}={self.generation.identifier}", query.args[0])

    @contextmanager
    def _main_patches(self, *, pilot_table=None, missing=None, dirty=None, stale_write=False):
        baseline = dict.fromkeys(rehearsal.TABLES, 0)
        baseline.update({"recipe_versions": 34, "users": 2, "seed_fingerprint": "synthetic"})
        populated = dict(baseline)
        for table in rehearsal.TABLES:
            if table not in rehearsal.PILOT_TABLES:
                populated[table] += 4
        populated["preference_events"] = baseline["preference_events"] + 5
        if pilot_table:
            populated[pilot_table] += 1
        if missing:
            populated[missing] = baseline[missing]
        replacement = dict(baseline)
        if dirty:
            replacement[dirty] = "changed"
        after_retries = dict(replacement)
        if stale_write:
            after_retries["recipe_version_publications"] += 1
        visits = tuple(
            rehearsal.Visit(
                user_id=f"user-{n}",
                handle=f"handle-{n}",
                entry_key=f"synthetic-key-{n}",
                cookie_header=f"recipe_lab_session=synthetic-credential-{n}; recipe_lab_csrf=fake",
                version_id=f"version-{n}",
                published=rehearsal.Publication(f"published-{n}", str(uuid4()), {"revision": 3}),
                pending=rehearsal.Publication(f"pending-{n}", str(uuid4()), {"revision": 2}),
                ingredient_request_id=f"request-{n}",
            )
            for n in (1, 2)
        )
        with ExitStack() as stack:
            stack.enter_context(patch.object(rehearsal, "_https_proxy", return_value=MagicMock()))
            stack.enter_context(patch.object(rehearsal, "_verify_storage"))
            stack.enter_context(patch.object(rehearsal, "_verify_binding"))
            stack.enter_context(patch.object(rehearsal, "_removed"))
            stack.enter_context(patch.object(rehearsal, "_verify_entry_budget", return_value=0))
            stack.enter_context(patch.object(sandbox, "_wait_for_fresh_abuse_window"))
            stack.enter_context(
                patch.object(sandbox, "_owned_container", side_effect=[True, False, True])
            )
            stack.enter_context(patch.object(sandbox, "_remove_owned_resource"))
            stack.enter_context(patch.object(rehearsal, "_verify_private_backend_status"))
            visitor = stack.enter_context(patch.object(rehearsal, "Visitor")).return_value
            visitor.request.return_value = {
                "status": "anonymous",
                "error": {"code": "demo_generation_changed"},
            }
            visitor.enter.return_value = {"user": {"id": "fresh"}}
            stack.enter_context(
                patch.object(
                    rehearsal,
                    "_database_counts",
                    side_effect=[
                        baseline,
                        populated,
                        populated,
                        replacement,
                        after_retries,
                        populated,
                        replacement,
                        after_retries,
                    ],
                )
            )
            stack.enter_context(patch.object(rehearsal, "_populate", return_value=visits))
            stack.enter_context(patch.object(rehearsal, "_deadline"))
            start = stack.enter_context(patch.object(sandbox, "start_generation"))
            destroy = stack.enter_context(patch.object(sandbox, "destroy_generation"))
            stdout = stack.enter_context(patch("sys.stdout", new_callable=io.StringIO))
            stderr = stack.enter_context(patch("sys.stderr", new_callable=io.StringIO))
            yield start, destroy, visitor, stdout, stderr

    def test_main_replays_both_visitors_after_expiry_and_interrupted_reset(self) -> None:
        with (
            self._main_patches() as (start, destroy, visitor, stdout, stderr),
            patch.object(sandbox, "_wait_for_fresh_abuse_window") as boundary,
        ):
            result = rehearsal.main(self.arguments)
        self.assertEqual(result, 0)
        self.assertEqual(boundary.call_count, 2)
        self.assertEqual(start.call_count, 3)
        first, second, third = [call.args[0] for call in start.call_args_list]
        self.assertEqual(len({first.identifier, second.identifier, third.identifier}), 3)
        self.assertEqual(
            destroy.call_args_list,
            [call(first), call(second), call(third), call(second), call(first)],
        )
        self.assertEqual(visitor.enter.call_args_list, [call(second), call(third)])
        for n in (1, 2):
            cookie = f"recipe_lab_session=synthetic-credential-{n}; recipe_lab_csrf=fake"
            visitor.request.assert_any_call("/api/auth/session", cookie_header=cookie)
            visitor.request.assert_any_call(
                "/api/auth/demo",
                method="POST",
                body={"entry_key": f"synthetic-key-{n}", "generation_id": str(first.identifier)},
                expected=409,
            )
            visitor.request.assert_any_call(f"/api/recipes/version-{n}", expected=404)
            visitor.request.assert_any_call(f"/api/recipe-drafts/pending-{n}", expected=404)
            visitor.request.assert_any_call(f"/api/ingredient-requests/request-{n}", expected=404)
            for kind in ("published", "pending"):
                calls = [
                    item.kwargs
                    for item in visitor.request.call_args_list
                    if item.args == (f"/api/recipe-drafts/{kind}-{n}/publish",)
                ]
                self.assertEqual([call["expected"] for call in calls], [401, 404] * 2)
                self.assertEqual([call["cookie_header"] for call in calls], [cookie, None] * 2)
                self.assertEqual(calls[0]["action_id"], calls[1]["action_id"])
                self.assertEqual(calls[0]["body"], calls[1]["body"])
        for secret in ("synthetic-credential", "synthetic-key", "pending-"):
            self.assertNotIn(secret, stdout.getvalue() + stderr.getvalue())
        self.assertIn("PASS", stdout.getvalue())

    def test_summary_requires_the_final_cleanup_to_succeed(self) -> None:
        args = [*self.arguments, "--summary", "sandbox.json", "--lifetime-seconds", "120"]
        with patch.object(rehearsal, "write_sandbox_summary") as write:
            with self._main_patches() as (_start, destroy, _visitor, _stdout, stderr):
                destroy.side_effect = [None] * 4 + [sandbox.SandboxOperationError("failed")]
                self.assertEqual(rehearsal.main(args), 1)
                self.assertIn("cleanup needs inspection", stderr.getvalue())
                write.assert_not_called()
            with self._main_patches():
                self.assertEqual(rehearsal.main(args), 0)
            write.assert_called_once_with(
                Path("sandbox.json"),
                backend_image=self.arguments[1],
                frontend_image=self.arguments[3],
                lifetime_seconds=120,
            )

    def test_missing_visitor_or_derived_evidence_does_not_prove_removal(self) -> None:
        for table in (
            "sandbox_visitor_entries",
            "recipe_drafts",
            "recipe_reports",
            "preference_events",
            "ingredient_catalog_audit_events",
            "recipe_editions",
            "recipe_version_publications",
            "recipe_structural_fingerprints",
            "recipe_duplicate_preflights",
            "recipe_duplicate_candidates",
            "recipe_duplicate_decisions",
        ):
            with self.subTest(table=table), self._main_patches(missing=table) as mocks:
                self.assertEqual(rehearsal.main(self.arguments), 1)
                mocks[0].assert_called_once()
                mocks[1].assert_called_once()

    def test_changed_seed_or_stale_write_stops_before_fresh_entry(self) -> None:
        for options in (
            {"dirty": "seed_fingerprint"},
            {"dirty": "recipe_reports"},
            {"stale_write": True},
        ):
            with self.subTest(options=options), self._main_patches(**options) as mocks:
                self.assertEqual(rehearsal.main(self.arguments), 1)
                self.assertEqual(mocks[0].call_count, 2)
                mocks[2].enter.assert_not_called()
                self.assertIn("FAIL", mocks[4].getvalue())

    def test_pilot_data_in_sandbox_fails_rehearsal(self) -> None:
        for table in rehearsal.PILOT_TABLES:
            with self.subTest(table=table), self._main_patches(pilot_table=table) as mocks:
                self.assertEqual(rehearsal.main(self.arguments), 1)
                mocks[0].assert_called_once()
                mocks[1].assert_called_once()

    def test_failed_start_is_cleaned_without_starting_replacement(self) -> None:
        with self._main_patches() as (start, destroy, _visitor, _stdout, stderr):
            start.side_effect = KeyboardInterrupt()
            result = rehearsal.main(self.arguments)
        self.assertEqual(result, 1)
        start.assert_called_once()
        destroy.assert_called_once_with(start.call_args.args[0])
        self.assertIn("FAIL", stderr.getvalue())

    def test_failed_cleanup_does_not_open_replacement(self) -> None:
        with self._main_patches() as (start, destroy, _visitor, _stdout, stderr):
            destroy.side_effect = sandbox.SandboxOperationError("Ownership verification failed.")
            result = rehearsal.main(self.arguments)
        self.assertEqual(result, 1)
        start.assert_called_once()
        self.assertIn("cleanup needs inspection", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
