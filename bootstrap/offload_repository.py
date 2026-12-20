"""Initialize the offload worker's shared Kopia connection from RunTipi settings."""
import os
from pathlib import Path
import subprocess
import tempfile


class RepositorySetupError(Exception):
    pass


def configure_repository(directory, binary):
    config = directory / "repository.config"
    password_file = directory / "password"

    # Existing manual and managed connections are authoritative for restores.
    if config.exists():
        if not config.is_file() or config.stat().st_size == 0 or not password_file.is_file():
            raise RepositorySetupError("Restore the existing Kopia connection and password files.")
        return

    prefix = "CODER_DEV_OFFLOAD_S3_"
    fields = {name: os.environ.get(prefix + name, "") for name in
              ("BUCKET", "ENDPOINT", "REGION", "PREFIX", "ACCESS_KEY", "SECRET_KEY",
               "PASSWORD", "CREATE")}
    if not any(value for name, value in fields.items() if name != "CREATE") and fields["CREATE"] != "true":
        return
    if not all(fields[key] for key in ("BUCKET", "PREFIX", "ACCESS_KEY", "SECRET_KEY", "PASSWORD")):
        raise RepositorySetupError("Fill in the S3 bucket, prefix, access key, secret key and Kopia password.")
    if not fields["PREFIX"].strip("/"):
        raise RepositorySetupError("Use a dedicated non-empty S3 prefix for workspace archives.")
    if any((directory / "state").glob("*/archive.json")):
        raise RepositorySetupError("Restore the original Kopia connection before offloading archived workspaces.")
    if password_file.exists() and password_file.read_text().rstrip("\r\n") != fields["PASSWORD"]:
        raise RepositorySetupError("The form password differs from the saved Kopia password.")

    with tempfile.TemporaryDirectory(prefix=".setup-", dir=directory) as work:
        staging = Path(work)
        staged_config = staging / "repository.config"
        env = dict(os.environ, KOPIA_CONFIG_PATH=str(staged_config),
                   KOPIA_PASSWORD=fields["PASSWORD"], KOPIA_CACHE_DIRECTORY=str(staging / "cache"),
                   KOPIA_LOG_DIR=str(staging), AWS_ACCESS_KEY_ID=fields["ACCESS_KEY"],
                   AWS_SECRET_ACCESS_KEY=fields["SECRET_KEY"])
        # Session credentials would expire and strand workspace restores.
        env.pop("AWS_SESSION_TOKEN", None)
        archive_prefix = fields["PREFIX"].rstrip("/") + "/"
        args = ["s3", f'--bucket={fields["BUCKET"]}', f"--prefix={archive_prefix}"]
        for option in ("ENDPOINT", "REGION"):
            if fields[option]:
                args.append(f"--{option.lower()}={fields[option]}")

        def run(*command):
            return subprocess.run([binary, *command], env=env, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  timeout=60, check=False).returncode == 0

        try:
            connected = run("repository", "connect", *args)
            if not connected and fields["CREATE"] == "true":
                connected = run("repository", "create", *args)
            if not connected or not staged_config.is_file() or staged_config.stat().st_size == 0:
                raise RepositorySetupError("Kopia S3 setup failed. Check the bucket, credentials and repository password.")
        except (OSError, subprocess.TimeoutExpired) as error:
            raise RepositorySetupError("Kopia S3 setup could not complete.") from error

        # Publish the config last. A retry can reuse a password written before an interruption.
        staged_password = staging / "password"
        staged_password.write_text(fields["PASSWORD"] + "\n")
        for file in (staged_password, staged_config):
            file.chmod(0o600)
            with file.open("rb") as stream:
                os.fsync(stream.fileno())
        if not password_file.exists():
            staged_password.replace(password_file)
        descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
            staged_config.replace(config)
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        print("Kopia S3 repository is ready.", flush=True)
