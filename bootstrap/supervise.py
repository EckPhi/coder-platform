"""Supervise Coder and its bootstrap lifecycle worker inside one container."""
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

UID = GID = 1000
READY = Path("/tmp/ready")
BOOTSTRAP = ["python3", "/opt/coder-platform/bootstrap/bootstrap.py"]
BOOTSTRAP_GRACE = 30 * 60
CODER_GRACE = 60


def launch(command, environment, groups=()):
    return subprocess.Popen(
        command, env=environment, user=UID, group=GID, extra_groups=groups,
        start_new_session=True,
    )


def kill_group(process):
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def finish(process, grace):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=grace)
        except subprocess.TimeoutExpired:
            print(f"{process.args[0]} exceeded its shutdown grace period.", flush=True)
    kill_group(process)
    return process.wait()


def stop_bootstrap(bootstrap, environment):
    deadline = time.monotonic() + BOOTSTRAP_GRACE
    if bootstrap is not None and bootstrap.poll() is None and finish(bootstrap, BOOTSTRAP_GRACE) == 0:
        return 0
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return 1
    # Cover shutdown during a bootstrap retry or before its signal handler is installed.
    shutdown = launch([*BOOTSTRAP, "stop"], environment)
    try:
        return shutdown.wait(timeout=remaining)
    except subprocess.TimeoutExpired:
        kill_group(shutdown)
        shutdown.wait()
        return 1


def main(socket_gid):
    stopping = False

    def stop(_signal, _frame):
        nonlocal stopping
        stopping = True

    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, stop)

    READY.unlink(missing_ok=True)
    # The server and its provisioners do not inherit bootstrap credentials.
    coder_env = {key: value for key, value in os.environ.items() if not key.startswith("CODER_DEV_")}
    bootstrap_env = {key: value for key, value in os.environ.items() if key != "CODER_PG_CONNECTION_URL"}
    port = os.environ.get("CODER_HTTP_ADDRESS", "0.0.0.0:7080").rsplit(":", 1)[-1]
    bootstrap_env.update(HOME="/state", CODER_URL=f"http://127.0.0.1:{port}")
    coder = launch(["/opt/coder", "server"], coder_env, (socket_gid,))
    bootstrap = None
    retry_at = 0
    try:
        while not stopping and coder.poll() is None:
            if bootstrap is not None and bootstrap.poll() is not None:
                READY.unlink(missing_ok=True)
                kill_group(bootstrap)
                bootstrap = None
                retry_at = time.monotonic() + 5
                print("Bootstrap exited. Retrying while Coder remains available.", flush=True)
            if bootstrap is None and time.monotonic() >= retry_at:
                bootstrap = launch(BOOTSTRAP, bootstrap_env)
            time.sleep(0.25)

        READY.unlink(missing_ok=True)
        if coder.poll() is not None:
            if bootstrap is not None:
                # The API is already unavailable. Stop the worker and any CLI it spawned.
                kill_group(bootstrap)
                bootstrap.wait()
            return 1
        # Keep the API reachable until workspace stop builds and journaling finish.
        status = stop_bootstrap(bootstrap, bootstrap_env)
        server_status = finish(coder, CODER_GRACE)
        return int(status != 0 or server_status not in (0, -signal.SIGTERM))
    finally:
        if bootstrap is not None and bootstrap.poll() is None:
            kill_group(bootstrap)
            bootstrap.wait()
        if coder.poll() is None:
            finish(coder, CODER_GRACE)
        READY.unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(main(int(sys.argv[1])))
