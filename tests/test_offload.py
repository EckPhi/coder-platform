"""Drill archive/restore transaction boundaries without a running Coder server."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

SOURCE = Path(__file__).resolve().parents[1] / "template/offload.py"
spec = importlib.util.spec_from_file_location("offload", SOURCE)
offload = importlib.util.module_from_spec(spec)
spec.loader.exec_module(offload)

WORKSPACE = "50cf8940-1fe5-474d-bd1f-fa095a6e260b"
RECORD = {"phase": "archiving", "snapshot": "123abc", "object": "kfa1234"}


class OffloadTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.workspace = offload.Workspace(root / "volume", root / "config", WORKSPACE)
        self.workspace.control.mkdir(parents=True)
        for kind in offload.KINDS:
            data = self.workspace.root / kind
            data.mkdir(parents=True)
            (data / "original").write_text(kind)
        (self.workspace.root / ".bind-migration-complete").touch()

    @contextmanager
    def archive_output(self):
        # The stream itself is exercised with Linux GNU tar and real Kopia.
        process = Mock()
        process.poll.return_value = 0
        process.wait.return_value = 0
        process.__enter__ = Mock(return_value=process)
        process.__exit__ = Mock(return_value=False)
        with patch.object(offload.subprocess, "Popen", return_value=process):
            yield json.dumps({"id": RECORD["snapshot"], "rootEntry": {"obj": RECORD["object"], "summ": {
                "numFailed": 0, "files": 1, "size": 1}}, "pins": [f"coder-offload-{WORKSPACE}"]}).encode()

    def test_failed_verification_preserves_local_storage(self):
        kopia = Mock()
        with self.archive_output() as archive:
            kopia.run.side_effect = [archive, offload.OffloadError("verify failed")]
            with self.assertRaises(offload.OffloadError):
                self.workspace.archive(kopia, lambda: True)
        self.workspace.verify_local()
        self.assertFalse(self.workspace.record.exists())

    def test_restart_after_verification_prevents_eviction(self):
        kopia = Mock()
        with self.archive_output() as archive:
            kopia.run.side_effect = [archive, b""]
            self.assertFalse(self.workspace.archive(kopia, lambda: False))
        self.workspace.verify_local()
        self.assertFalse(self.workspace.record.exists())

    def test_archive_journal_survives_partial_eviction_and_repository_outage(self):
        offload.write_json(self.workspace.record, RECORD)
        hold = self.workspace.scratch / "hold"
        hold.mkdir(parents=True)
        (self.workspace.root / "home").rename(hold / "home")
        kopia = Mock()
        kopia.run.side_effect = offload.OffloadError("repository unavailable")
        with patch.object(offload.subprocess, "run"), self.assertRaises(offload.OffloadError):
            self.workspace.restore(kopia)
        self.assertEqual(json.loads(self.workspace.record.read_text())["phase"], "archived")
        self.assertEqual((hold / "home/original").read_text(), "home")
        self.assertEqual((hold / "source/original").read_text(), "source")
        self.assertFalse((self.workspace.root / "home").exists())

    def test_partial_restore_resumes_without_overwriting_published_directory(self):
        offload.write_json(self.workspace.record, {**RECORD, "phase": "restoring"})
        stage = self.workspace.scratch / "restore"
        stage.mkdir(parents=True)
        (self.workspace.root / "source").rename(stage / "source")
        kopia = Mock()
        with patch.object(offload.subprocess, "run"):
            self.workspace.restore(kopia)
        self.workspace.verify_local()
        self.assertFalse(self.workspace.record.exists())
        self.assertEqual((self.workspace.root / "source/original").read_text(), "source")
        self.assertEqual((self.workspace.root / "home/original").read_text(), "home")
        kopia.run.assert_not_called()

    def test_conflicting_live_data_is_never_overwritten(self):
        offload.write_json(self.workspace.record, {**RECORD, "phase": "archived"})
        with self.assertRaises(offload.OffloadError):
            self.workspace.restore(Mock())
        self.workspace.verify_local()
        self.assertTrue(self.workspace.record.exists())

    def test_eligibility_requires_stopped_unused_matching_template(self):
        now = datetime.now(timezone.utc)
        old = (now - timedelta(hours=9)).isoformat()
        workspace = {"last_used_at": old, "latest_build": {
            "id": "stopped-build", "status": "stopped", "transition": "stop",
            "template_version_name": "opted-version", "job": {"completed_at": old},
        }}
        self.assertEqual(offload.eligible(workspace, "opted-version", now, 8), "stopped-build")
        self.assertIsNone(offload.eligible(workspace, "different-version", now, 8))
        workspace["latest_build"]["job"]["completed_at"] = now.isoformat()
        self.assertIsNone(offload.eligible(workspace, "opted-version", now, 8))
        workspace["latest_build"]["job"]["completed_at"] = old
        workspace["last_used_at"] = now.isoformat()
        self.assertIsNone(offload.eligible(workspace, "opted-version", now, 8))
        workspace["latest_build"]["status"] = "starting"
        self.assertIsNone(offload.eligible(workspace, "opted-version", now, 8))
