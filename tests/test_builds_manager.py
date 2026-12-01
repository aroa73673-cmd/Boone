"""Unit tests for BuildManager job lifecycle without contacting GitHub."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools")
)
import boone_builds  # noqa: E402
import boone_workspace  # noqa: E402


class BuildManagerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.mgr = boone_builds.BuildManager(self._tmp.name)

    def test_create_registry_build_without_github_stays_queued_or_errors_clearly(self) -> None:
        # Without GitHub token, create_build should still persist a job and surface configuration state.
        try:
            job = self.mgr.create_build(
                target_type="registry",
                app_slug="boone",
                project_id=None,
                workspace_mgr=None,
                lane="build",
                scheme="BooneApp",
                configuration="Release",
                build_unsigned=True,
                build_signed=False,
                export_method="ad-hoc",
                backend="github_actions",
            )
        except boone_builds.BuildError as err:
            # Acceptable: explicit configuration error rather than a fake success.
            self.assertIn(err.status, (400, 503))
            return
        self.assertIn(job["status"], ("queued", "failed", "requested", "waiting"))
        self.assertTrue(job["build_id"])
        loaded = self.mgr.get_job(job["build_id"], refresh=False)
        self.assertEqual(loaded["build_id"], job["build_id"])

    def test_workspace_build_requires_existing_project(self) -> None:
        ws = boone_workspace.WorkspaceManager(self._tmp.name)
        with self.assertRaises(boone_builds.BuildError):
            self.mgr.create_build(
                target_type="workspace",
                app_slug="",
                project_id="0" * 32,
                workspace_mgr=ws,
                backend="macos_worker",
            )

    def test_workspace_github_dispatch_requires_transfer_secret(self) -> None:
        mgr = boone_builds.BuildManager(
            self._tmp.name + "/gh",
            github_token="token",
            github_repository="owner/Boone",
        )

        class _Workspace:
            def get_project(self, project_id: str) -> dict:
                return {
                    "name": "Demo",
                    "display_name": "Demo",
                    "bundle_id": "com.example.demo",
                    "scheme": "Demo",
                    "capabilities": {"rebuildable": True, "limitations": []},
                }

            def export_project_zip(self, project_id: str, dest: str) -> dict:
                with open(dest, "wb") as handle:
                    handle.write(b"zip")
                return {"sha256": "ab" * 32, "size_bytes": 3}

        with self.assertRaises(boone_builds.BuildError) as caught:
            mgr.create_build(
                target_type="workspace",
                project_id="b" * 32,
                workspace_mgr=_Workspace(),
                backend="github_actions",
            )
        self.assertEqual(caught.exception.status, 503)
        self.assertIn("BOONE_TRANSFER_SECRET", str(caught.exception))
        jobs = mgr.list_jobs()
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["status"], "failed")
        self.assertIsNone(jobs[0]["github_run_id"])

    def test_cleanup_deletes_ephemeral_workspace_release(self) -> None:
        mgr = boone_builds.BuildManager(
            self._tmp.name + "/cleanup",
            github_token="token",
            github_repository="owner/Boone",
        )
        calls = []

        def fake_request(path, method="GET", payload=None, accept="application/vnd.github+json"):
            calls.append((path, method))
            return {}

        mgr._gh_request = fake_request
        job = {"build_id": "c" * 32, "release_tag": "boone-stage-abc", "release_id": 42}
        mgr._cleanup_ephemeral_release(job)
        self.assertIsNone(job["release_tag"])
        self.assertIsNone(job["release_id"])
        self.assertIn(("/repos/owner/Boone/releases/42", "DELETE"), calls)
        self.assertIn(("/repos/owner/Boone/git/refs/tags/boone-stage-abc", "DELETE"), calls)

    def test_cancel_terminal_job_is_safe(self) -> None:
        job_id = "a" * 32
        job_dir = os.path.join(self._tmp.name, "builds", job_id)
        os.makedirs(job_dir, mode=0o700)
        payload = {
            "build_id": job_id,
            "status": "succeeded",
            "target_type": "registry",
            "app_slug": "boone",
            "app_name": "Boone",
            "artifacts": [],
            "steps": [],
            "created_at": "2026-01-01T00:00:00+00:00",
            "updated_at": "2026-01-01T00:00:00+00:00",
        }
        with open(os.path.join(job_dir, "job.json"), "w", encoding="utf-8") as handle:
            json.dump(payload, handle)
        cancelled = self.mgr.cancel_job(job_id)
        self.assertEqual(cancelled["status"], "succeeded")

    def test_worker_claim_returns_queued_mac_worker_job(self) -> None:
        ws = boone_workspace.WorkspaceManager(self._tmp.name)
        # Generate a tiny rebuildable project via reconstruct path if available.
        try:
            project = ws.create_from_spec(
                {
                    "app_name": "WorkerApp",
                    "bundle_id": "com.boone.workerapp",
                    "minimum_ios": "17.0",
                    "screens": [{"name": "HomeView", "title": "Home"}],
                }
            )
        except Exception as exc:  # pragma: no cover - depends on reconstruct helpers
            self.skipTest("workspace create_from_spec unavailable: %s" % exc)

        job = self.mgr.create_build(
            target_type="workspace",
            app_slug="workerapp",
            project_id=project["project_id"],
            workspace_mgr=ws,
            backend="macos_worker",
            build_unsigned=True,
        )
        self.assertEqual(job.get("backend"), "macos_worker")
        claimed = self.mgr.claim_worker_job("test-worker")
        self.assertIsNotNone(claimed)
        self.assertEqual(claimed["build_id"], job["build_id"])
        self.assertIn(claimed["status"], ("running", "claimed", "in_progress"))


if __name__ == "__main__":
    unittest.main()
