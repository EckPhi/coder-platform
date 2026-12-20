"""Initialize the offload worker's shared Kopia connection from RunTipi settings."""
import os
from pathlib import Path
import re
import subprocess
import tempfile


class RepositorySetupError(Exception):
    pass


# Provider response bodies, request URLs and Kopia stderr may contain credentials.
# Match known diagnostics and render only fixed messages, never captured text.
S3_ERRORS = (
    (r"\bSignatureDoesNotMatch\b|request signature we calculated does not match", "SignatureDoesNotMatch"),
    (r"\bInvalidAccessKeyId\b|access key id you provided does not exist", "InvalidAccessKeyId"),
    (r"\b(?:ExpiredToken|InvalidToken)\b", "invalid or expired S3 token"),
    (r"\b(?:AuthorizationHeaderMalformed|IncorrectEndpoint|PermanentRedirect)\b|wrong region",
     "S3 endpoint or signing region mismatch"),
    (r"\bNoSuchBucket\b|specified bucket does not exist", "NoSuchBucket"),
    (r"\bAccessDenied\b|access denied|\bforbidden\b", "AccessDenied"),
    (r"\b(?:NotImplemented|UnsupportedOperation)\b|not implemented", "S3 operation not supported"),
    (r"\bXAmzContentSHA256Mismatch\b", "XAmzContentSHA256Mismatch"),
    (r"\b(?:InvalidRequest|InvalidArgument|InvalidBucketName|MissingContentLength)\b"
     r"|invalid request|missing content.length", "S3 rejected the request"),
    (r"\b(?:SlowDown|Throttling|TooManyRequests)\b", "S3 rate limit"),
    (r"invalid (?:repository )?password|wrong (?:repository )?password|incorrect (?:repository )?password"
     r"|unable to decrypt (?:the )?repository", "Kopia repository password rejected"),
    (r"\bNoSuchKey\b|specified key does not exist|BLOB not found|repository not initialized"
     r"|repository does not exist", "repository metadata not found"),
    (r"x509:|tls handshake|certificate verify|certificate signed by unknown authority", "TLS connection failed"),
    (r"no such host|temporary failure in name resolution|server misbehaving", "DNS lookup failed"),
    (r"connection refused|network is unreachable", "S3 endpoint unreachable"),
    (r"i/o timeout|connection timed out|deadline exceeded", "S3 request timed out"),
)
HTTP_STATUS = re.compile(r"\b(?:http(?:/\d(?:\.\d)?)?\s+|status(?:\s+code|code)?[\s:=]+)([45]\d{2})\b", re.I)


def kopia_failure(stderr, returncode):
    for pattern, diagnostic in S3_ERRORS:
        if re.search(pattern, stderr, re.I):
            return diagnostic
    status = HTTP_STATUS.search(stderr)
    if status:
        return f"HTTP {int(status[1])}"
    return f"unrecognized error (exit {returncode})"


def run_repository(binary, operation, args, env):
    with tempfile.TemporaryFile() as errors:
        try:
            result = subprocess.run([binary, "repository", operation, *args], env=env,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=errors, timeout=60, check=False)
        except subprocess.TimeoutExpired as error:
            raise RepositorySetupError(f"Kopia S3 {operation} timed out.") from error
        except OSError as error:
            raise RepositorySetupError(f"Kopia S3 {operation} could not start.") from error
        if result.returncode == 0:
            return None
        # The final lines contain Kopia's summary. Keep the read bounded.
        errors.seek(max(0, errors.tell() - 65536))
        return f"{operation}: {kopia_failure(errors.read().decode(errors='replace'), result.returncode)}"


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

        failure = run_repository(binary, "connect", args, env)
        if failure and fields["CREATE"] == "true":
            failure_to_create = run_repository(binary, "create", args, env)
            failure = f"{failure}. {failure_to_create}" if failure_to_create else None
        if failure:
            raise RepositorySetupError(f"Kopia S3 setup failed. {failure}.")
        if not staged_config.is_file() or staged_config.stat().st_size == 0:
            raise RepositorySetupError("Kopia completed S3 setup without saving a connection file.")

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
