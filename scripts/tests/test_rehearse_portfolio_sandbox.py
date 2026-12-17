import io
import json
import ssl
import unittest
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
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
                    side_effect=[baseline, populated, replacement, after_retries],
                )
            )
            stack.enter_context(patch.object(rehearsal, "_populate", return_value=visits))
            stack.enter_context(patch.object(rehearsal, "_deadline"))
            start = stack.enter_context(patch.object(sandbox, "start_generation"))
            destroy = stack.enter_context(patch.object(sandbox, "destroy_generation"))
            stdout = stack.enter_context(patch("sys.stdout", new_callable=io.StringIO))
            stderr = stack.enter_context(patch("sys.stderr", new_callable=io.StringIO))
            yield start, destroy, visitor, stdout, stderr

    def test_main_replays_both_visitors_and_cleans_both_generations(self) -> None:
        with self._main_patches() as (start, destroy, visitor, stdout, stderr):
            result = rehearsal.main(self.arguments)
        self.assertEqual(result, 0)
        self.assertEqual(start.call_count, 2)
        first, second = [call.args[0] for call in start.call_args_list]
        self.assertNotEqual(first.identifier, second.identifier)
        self.assertEqual([call.args[0] for call in destroy.call_args_list], [first, second, first])
        visitor.enter.assert_called_once_with(second)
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
                self.assertEqual([call["expected"] for call in calls], [401, 404])
                self.assertEqual([call["cookie_header"] for call in calls], [cookie, None])
                self.assertEqual(calls[0]["action_id"], calls[1]["action_id"])
                self.assertEqual(calls[0]["body"], calls[1]["body"])
        for secret in ("synthetic-credential", "synthetic-key", "pending-"):
            self.assertNotIn(secret, stdout.getvalue() + stderr.getvalue())
        self.assertIn("PASS", stdout.getvalue())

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
