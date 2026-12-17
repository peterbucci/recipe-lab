from __future__ import annotations

import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from scripts.extract_playwright_failure_location import (
    extract_failure_location,
    main,
    sandbox_failure_location,
)


class ExtractPlaywrightFailureLocationTests(unittest.TestCase):
    def test_sandbox_reports_only_known_spec_names_and_coordinates(self) -> None:
        private = "raw private text\n    at helper (/work/frontend/e2e/sandbox/"
        self.assertIsNone(sandbox_failure_location(private + "unknown.spec.ts:15:6)"))
        self.assertIsNone(sandbox_failure_location(private + "portfolio-sandbox.spec.ts:15:6) raw"))
        for spec in ("portfolio-sandbox", "public-recommenders"):
            log = private + f"{spec}.spec.ts:15:6)\nmore private text"
            self.assertEqual(sandbox_failure_location(log), f"{spec}.spec.ts:15:6")
            self.assertIsNone(extract_failure_location(log))

    def test_extracts_first_spec_location_after_ignoring_stage_helpers(self) -> None:
        spec_path = "/work/frontend/e2e/release/community-release-gate.spec.ts"
        support_path = "/work/frontend/e2e/release/community-release-gate-support.ts"
        publication_path = "/work/frontend/e2e/release/community-release-publication-stages.ts"
        log = f"""
        1) [chromium] › e2e/release/community-release-gate.spec.ts:549:7
        RCP32_PRIVATE_REQUEST_CONTEXT_CANARY secret@example.invalid
            at publishDistinctOriginal ({support_path}:324:22)
            at publishRootRecipe ({publication_path}:337:9)
            at <anonymous> ({spec_path}:57:9)
            at another helper ({spec_path}:999:4)
        """
        self.assertEqual(
            extract_failure_location(log),
            (57, 9),
        )

    def test_ignores_headers_and_unrelated_stack_frames(self) -> None:
        log = """
        [chromium] › e2e/release/community-release-gate.spec.ts:549:7
            at helper (/work/frontend/e2e/smoke/home.spec.ts:480:5)
        """
        self.assertIsNone(extract_failure_location(log))

    def test_cli_never_copies_private_log_content(self) -> None:
        canary = "RCP32_PRIVATE_MODERATOR_NOTE_CANARY"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "browser.log"
            path.write_text(
                canary
                + "\n    at helper (C:\\work\\frontend\\e2e\\release\\"
                + "community-release-gate.spec.ts:1017:9)\n",
                encoding="utf-8",
            )
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(main(["extract", str(path)]), 0)
        self.assertEqual(output.getvalue(), "1017:9\n")
        self.assertNotIn(canary, output.getvalue())


if __name__ == "__main__":
    unittest.main()
