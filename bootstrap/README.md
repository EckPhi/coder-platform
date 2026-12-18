# Bootstrap lifecycle

`server.sh` prepares app-data and volume permissions, stages Kopia, and
starts the supervisor under Tini. The supervisor starts Coder and bootstrap
as UID 1000. Coder receives the Docker socket group. Bootstrap waits for
Coder's API, and container readiness requires both the API and bootstrap.
The supported first-user API
creates an administrator only on HTTP 404. Other HTTP errors never trigger
creation. It authenticates, discovers the organization, invokes `templates push`
with a content-derived version name and creates the default workspace once.
The initial agent must connect before successful setup is recorded.

The mode-0600 atomic state file stores the identity, session token, template
fingerprint, default workspace ID/name and completion state. A crash releases
an advisory file lock. Initial build failures can be retried; completed
workspaces are left alone, including stopped/deleted ones. Changing a password
in the UI requires updating the installer credential after token expiry.

Bootstrap errors leave container readiness false. The supervisor retries
bootstrap while Coder stays available. CLI/API response details are inspected in Coder, not
echoed into potentially public installation logs.

The custom runtime image contains bootstrap and the digest-pinned template.

`lifecycle.py` supplies the equivalent of pre-stop/post-start handling through
Docker SIGTERM and supervisor ordering. Bootstrap has thirty minutes to stop
running Coder workspaces before the supervisor signals Coder. It journals IDs and template versions
before issuing any stop. The journal survives recreation and backups. Startup
resumes that set only; subsequent checks remove entries once running. Deleted
workspaces and later user/scheduler stops are respected. A failed/forced stop
cannot prevent RunTipi's backup, so logs explicitly require manual verification.
Workspace resumes are retried every 30 seconds. A resume error is logged and
kept in the journal, but does not make the Coder app unhealthy; bootstrap
continues retrying without submitting duplicate start builds.
The release pilot exercises graceful shutdown and resume with a disposable Docker workspace.

Kopia backs up source and home from the retained workspace volume. See the
[recovery guide](../docs/recovery.md) for verified, staged restores.
