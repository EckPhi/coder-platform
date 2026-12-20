"""Archive stopped workspace storage and restore it under the same per-workspace lock."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time

KINDS = ("home", "source")
UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
OBJECT = re.compile(r"k[0-9a-f]+")
SNAPSHOT = re.compile(r"[0-9a-f]+")
TAR_METADATA = ("--numeric-owner", "--acls", "--xattrs", "--xattrs-include=*")
COMMAND_TIMEOUT = 1800


class OffloadError(Exception):
    pass


def sync_directory(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def write_json(path, value):
    temporary = path.with_suffix(".tmp")
    with temporary.open("w") as stream:
        json.dump(value, stream)
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(path)
    sync_directory(path.parent)


def directory(path):
    return path.is_dir() and not path.is_symlink()


class Workspace:
    def __init__(self, volume, configuration, workspace_id):
        if not UUID.fullmatch(workspace_id):
            raise OffloadError("Invalid workspace UUID")
        self.id = workspace_id
        self.root = volume / workspace_id
        self.scratch = volume / ".offload" / workspace_id
        self.control = configuration / "state" / workspace_id
        self.record = self.control / "archive.json"
        self.opt_in = self.control / "opt-in.json"
        self.configuration = configuration

    @contextmanager
    def locked(self, nonblocking=False):
        self.control.mkdir(mode=0o700, parents=True, exist_ok=True)
        with (self.control / "lock").open("a") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX | (fcntl.LOCK_NB if nonblocking else 0))
            yield

    def verify_local(self):
        if not directory(self.root) or not (self.root / ".bind-migration-complete").is_file():
            raise OffloadError("Storage initialization is missing")
        if not all(directory(self.root / kind) for kind in KINDS):
            raise OffloadError("Workspace home or source is missing")

    def move_to_hold(self, record):
        hold = self.scratch / "hold"
        hold.mkdir(mode=0o700, parents=True, exist_ok=True)
        for kind in KINDS:
            live = self.root / kind
            moved = hold / kind
            if directory(live) and not os.path.lexists(moved):
                live.rename(moved)
            elif os.path.lexists(live) or not directory(moved):
                raise OffloadError("Archive transaction has conflicting storage")
        subprocess.run(["sync", "-f", self.root], check=True)
        record["phase"] = "archived"
        write_json(self.record, record)
        return hold

    def archive(self, kopia, still_stopped):
        self.verify_local()
        with tempfile.TemporaryFile() as tar_errors:
            with subprocess.Popen(
                ["tar", *TAR_METADATA, "--sparse", "-C", self.root, "-cf", "-", *KINDS],
                stdout=subprocess.PIPE, stderr=tar_errors,
            ) as tar:
                try:
                    output = kopia.run(
                        "snapshot", "create", "--json", "--fail-fast", "--force-disable-actions",
                        "--pin", f"coder-offload-{self.id}", "--stdin-file", "workspace.tar",
                        f"/coder-offload/{self.id}", stdin=tar.stdout,
                    )
                finally:
                    tar.stdout.close()
                    if tar.poll() is None:
                        # If Kopia returned early, closing its read end breaks the pipe.
                        try:
                            tar.wait(timeout=10)
                        except subprocess.TimeoutExpired:
                            tar.kill()
                if tar.wait() or tar_errors.tell():
                    raise OffloadError("Tar could not capture the complete workspace")
        manifest = json.loads(output)
        summary = manifest["rootEntry"]["summ"]
        object_id = manifest["rootEntry"]["obj"]
        snapshot_id = manifest["id"]
        if (manifest.get("incomplete") or summary.get("numFailed") or summary.get("numIgnoredErrors")
                or summary.get("files") != 1 or summary.get("size", 0) <= 0
                or f"coder-offload-{self.id}" not in manifest.get("pins", ())
                or not OBJECT.fullmatch(object_id) or not SNAPSHOT.fullmatch(snapshot_id)):
            raise OffloadError("Kopia did not report a complete pinned archive")
        kopia.run("snapshot", "verify", "--verify-files-percent=100", snapshot_id)
        if not still_stopped():
            return False
        # The verified remote reference is durable before moving either directory.
        record = {"phase": "archiving", "snapshot": snapshot_id, "object": object_id}
        write_json(self.record, record)
        hold = self.move_to_hold(record)
        shutil.rmtree(hold)
        return True

    def restore(self, kopia):
        if not self.record.exists():
            return
        record = json.loads(self.record.read_text())
        if not OBJECT.fullmatch(record["object"]) or not SNAPSHOT.fullmatch(record["snapshot"]):
            raise OffloadError("Invalid Kopia archive reference")
        if record["phase"] == "archiving":
            self.move_to_hold(record)
        stage = self.scratch / "restore"
        if record["phase"] == "archived":
            if any(os.path.lexists(self.root / kind) for kind in KINDS):
                raise OffloadError("Restore refused to overwrite live workspace data")
            if stage.exists():
                shutil.rmtree(stage)
            stage.mkdir(mode=0o700, parents=True)
            # Kopia interprets .tar output paths as requests to wrap the file in another tar.
            blob = stage / "archive.download"
            kopia.run("snapshot", "restore", record["object"] + "/workspace.tar", str(blob),
                      "--no-ignore-permission-errors")
            extracted = subprocess.run(
                ["tar", *TAR_METADATA, "--same-permissions", "-C", stage, "-xf", blob],
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=COMMAND_TIMEOUT,
            )
            if extracted.returncode or extracted.stderr:
                raise OffloadError("Tar could not restore the complete workspace")
            blob.unlink()
            if not all(directory(stage / kind) for kind in KINDS):
                raise OffloadError("Kopia archive lacks workspace directories")
            subprocess.run(["sync", "-f", stage], check=True)
            record["phase"] = "restoring"
            write_json(self.record, record)
        elif record["phase"] != "restoring":
            raise OffloadError("Unknown archive transaction phase")
        for kind in KINDS:
            live = self.root / kind
            source = stage / kind
            if directory(source) and not os.path.lexists(live):
                source.rename(live)
            elif os.path.lexists(source) or not directory(live):
                raise OffloadError("Restore transaction has conflicting storage")
        self.verify_local()
        subprocess.run(["sync", "-f", self.root], check=True)
        self.record.unlink()
        sync_directory(self.control)
        if self.scratch.exists():
            shutil.rmtree(self.scratch)


class Kopia:
    def __init__(self, binary, configuration):
        self.binary = binary
        self.configuration = configuration

    def run(self, *args, stdin=None):
        environment = dict(os.environ, KOPIA_CONFIG_PATH=str(self.configuration / "repository.config"))
        environment["KOPIA_PASSWORD"] = (self.configuration / "password").read_text().rstrip("\r\n")
        if not environment["KOPIA_PASSWORD"]:
            raise OffloadError("Kopia repository password file is empty")
        with tempfile.TemporaryDirectory(prefix="coder-kopia-") as temporary:
            environment.update(KOPIA_CACHE_DIRECTORY=temporary, KOPIA_LOG_DIR=temporary)
            # Every operation uses a new cache, including verification and restore.
            result = subprocess.run(
                [self.binary, *args], env=environment, stdin=stdin if stdin is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=COMMAND_TIMEOUT,
            )
        if result.returncode:
            # The repository backend can include credentials in its diagnostics.
            raise OffloadError(f"Kopia {args[1]} failed (exit {result.returncode})")
        return result.stdout


def eligible(workspace, version, now, inactive_hours):
    build = workspace.get("latest_build") or {}
    if (build.get("status") != "stopped" or build.get("transition") != "stop"
            or build.get("template_version_name") != version or workspace.get("deleting_at")):
        return None
    stamps = [workspace.get("last_used_at"), (build.get("job") or {}).get("completed_at")]
    if not all(stamps):
        return None
    try:
        last_activity = max(datetime.fromisoformat(value) for value in stamps)
        if (now - last_activity).total_seconds() / 3600 >= inactive_hours:
            return build["id"]
    except (ValueError, KeyError, TypeError):
        return None


def scan(api, volume, configuration, kopia, inactive_hours):
    from lifecycle import workspaces

    for item in workspaces(api):
        if not UUID.fullmatch(item["id"]):
            continue
        workspace = Workspace(volume, configuration, item["id"])
        if not workspace.opt_in.is_file() or workspace.record.exists():
            continue
        try:
            with workspace.locked(nonblocking=True):
                if not workspace.opt_in.is_file() or workspace.record.exists():
                    continue
                opted = json.loads(workspace.opt_in.read_text())
                if opted["template"] != item.get("template_id"):
                    continue
                now = datetime.now(timezone.utc)
                build = eligible(item, opted["version"], now, inactive_hours)
                if not build:
                    continue

                def still_stopped():
                    status, current = api.request("GET", f"/api/v2/workspaces/{workspace.id}")
                    return status == 200 and eligible(current, opted["version"], now, inactive_hours) == build

                if still_stopped() and workspace.archive(kopia, still_stopped):
                    print(f"Offloaded workspace {workspace.id}", flush=True)
        except BlockingIOError:
            continue
        except (OffloadError, OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
            print(f"Offload deferred for {workspace.id}: {safe_error(error)}", flush=True)


def safe_error(error):
    return str(error) if isinstance(error, OffloadError) else type(error).__name__


def worker(volume, configuration, kopia):
    from bootstrap import API
    from lifecycle import LifecycleError
    from offload_repository import configure_repository, RepositorySetupError

    api = API(os.environ["CODER_URL"])
    hours = float(os.environ.get("CODER_DEV_OFFLOAD_IDLE_HOURS", "168"))
    if not math.isfinite(hours) or hours < 1:
        raise OffloadError("Inactive hours must be at least one")
    while True:
        try:
            configure_repository(configuration, kopia.binary)
            if os.environ.get("CODER_DEV_OFFLOAD_ENABLED") == "true":
                api.token = json.loads(Path("/bootstrap/state.json").read_text())["session_token"]
                scan(api, volume, configuration, kopia, hours)
        except RepositorySetupError as error:
            print(f"Offload setup deferred: {error}", flush=True)
        except (LifecycleError, OSError, ValueError, KeyError) as error:
            print(f"Offload scan deferred: {safe_error(error)}", flush=True)
        time.sleep(300)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("scan", "restore", "opt-in"))
    parser.add_argument("--volume", type=Path, default=Path("/persistent"))
    parser.add_argument("--configuration", type=Path, default=Path("/offload"))
    parser.add_argument("--binary", default="/legacy/runtime/bin/kopia")
    args = parser.parse_args()
    kopia = Kopia(args.binary, args.configuration)
    if args.action == "scan":
        worker(args.volume, args.configuration, kopia)
        return
    workspace = Workspace(args.volume, args.configuration, os.environ["WORKSPACE_ID"])
    # The storage initializer holds the same lock across restore and migration.
    if args.action == "restore":
        workspace.restore(kopia)
    elif os.environ["WORKSPACE_OFFLOAD"] == "true":
        write_json(workspace.opt_in, {"template": os.environ["WORKSPACE_TEMPLATE"],
                                      "version": os.environ["WORKSPACE_TEMPLATE_VERSION"]})
    else:
        workspace.opt_in.unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        main()
    except (OffloadError, OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        raise SystemExit(f"Workspace offload: {safe_error(error)}") from None
