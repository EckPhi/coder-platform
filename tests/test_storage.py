"""Exercise the migration command without a Docker daemon."""

from pathlib import Path
import os
import re
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "template/storage-migrate.sh"
WORKSPACE = "50cf8940-1fe5-474d-bd1f-fa095a6e260b"


def setup(root):
    script = SCRIPT.read_text()
    for mount in ("/persistent", "/cache-storage", "/legacy", "/offload"):
        script = re.sub(re.escape(mount) + r"(?![.])", lambda _: str(root / mount[1:]), script)
    # Ownership and the file lock are exercised in the Linux Docker pilot.
    script = script.replace("chown 1000:1000", "true").replace("flock -x 9", "true")
    env = dict(os.environ, WORKSPACE_ID=WORKSPACE, WORKSPACE_OFFLOAD="false")
    return script, env


class StorageMigrationTests(unittest.TestCase):
    def test_unmarked_destination_fails_without_overwriting_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home = root / "persistent" / WORKSPACE / "home"
            home.mkdir(parents=True)
            (home / "important").write_text("keep me")
            script, environment = setup(root)
            result = subprocess.run(["bash", "-ec", script, "workspace-storage", SCRIPT.with_name("offload.py").read_text()], env=environment,
                                    text=True, capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("exists without a completion marker", result.stderr)
            self.assertEqual((home / "important").read_text(), "keep me")
            self.assertFalse((home.parent / ".bind-migration-complete").exists())

    def test_migration_preserves_originals_links_and_current_named_data(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            legacy = root / "legacy/workspaces" / WORKSPACE
            (legacy / "home").mkdir(parents=True)
            (legacy / "source").mkdir()
            (legacy / "home/settings").write_text("original")
            (legacy / "source/main.py").write_text("print('hello')")
            (legacy / "home/broken").symlink_to("missing")
            script, environment = setup(root)
            def run():
                result = subprocess.run(["bash", "-ec", script, "workspace-storage", SCRIPT.with_name("offload.py").read_text()], env=environment,
                                        text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)
            run()
            destination = root / "persistent" / WORKSPACE
            self.assertEqual((destination / "home/settings").read_text(), "original")
            self.assertTrue((destination / "home/broken").is_symlink())
            self.assertEqual(os.readlink(destination / "home/broken"), "missing")
            self.assertEqual((destination / "source/main.py").read_text(), "print('hello')")
            self.assertTrue((legacy / "home/settings").exists())
            self.assertEqual(list((root / "cache-storage" / WORKSPACE).iterdir()), [])
            (destination / "home/settings").write_text("new version")
            run()
            self.assertEqual((destination / "home/settings").read_text(), "new version")


if __name__ == "__main__":
    unittest.main()
