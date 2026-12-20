"""Protect saved archive connections during RunTipi-managed setup."""
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

source = Path(__file__).resolve().parents[1] / "bootstrap/offload_repository.py"
spec = importlib.util.spec_from_file_location("offload_repository", source)
repository = importlib.util.module_from_spec(spec)
spec.loader.exec_module(repository)

SETTINGS = {
    "CODER_DEV_OFFLOAD_S3_BUCKET": "pilot-bucket",
    "CODER_DEV_OFFLOAD_S3_PREFIX": "new-archives",
    "CODER_DEV_OFFLOAD_S3_ACCESS_KEY": "fixture",
    "CODER_DEV_OFFLOAD_S3_SECRET_KEY": "fixture-secret",
    "CODER_DEV_OFFLOAD_S3_PASSWORD": "fixture-password",
}


class OffloadRepositoryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def test_existing_repository_takes_precedence_over_form_settings(self):
        config = self.directory / "repository.config"
        password = self.directory / "password"
        config.write_text("existing configuration")
        password.write_text("existing password")
        with patch.dict(os.environ, SETTINGS, clear=True), patch.object(repository.subprocess, "run") as run:
            repository.configure_repository(self.directory, "kopia")
        run.assert_not_called()
        self.assertEqual(config.read_text(), "existing configuration")
        self.assertEqual(password.read_text(), "existing password")

    def test_refuses_to_change_repository_when_archive_records_exist(self):
        archive = self.directory / "state" / "workspace" / "archive.json"
        archive.parent.mkdir(parents=True)
        archive.write_text("{}")
        with patch.dict(os.environ, SETTINGS, clear=True), patch.object(repository.subprocess, "run") as run:
            with self.assertRaisesRegex(repository.RepositorySetupError, "original Kopia connection"):
                repository.configure_repository(self.directory, "kopia")
        run.assert_not_called()

    def test_failed_connection_leaves_no_committed_files(self):
        with patch.dict(os.environ, SETTINGS, clear=True), patch.object(repository.subprocess, "run") as run:
            run.return_value.returncode = 1
            with self.assertRaisesRegex(repository.RepositorySetupError, "setup failed"):
                repository.configure_repository(self.directory, "kopia")
        self.assertEqual(list(self.directory.iterdir()), [])
        self.assertEqual(run.call_args.args[0][1:3], ["repository", "connect"])
