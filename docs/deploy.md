# Deploying Coder Platform

The [runtime release](https://github.com/EckPhi/coder-platform/releases) publishes
one digest for Linux AMD64 and ARM64. Its image contains Coder, the bootstrap,
the Kopia binary, the offload worker, and the Terraform templates with a
workspace image lock. The published GHCR package also holds the separately
versioned workspace image tags.

[The RunTipi store](https://github.com/EckPhi/mistborn-store/tree/main/apps/coder-dev)
pins the runtime release and provides the routing, settings, state, volume
mounts and PostgreSQL service. The same image runs in four roles:

- `assets` initializes app-data and stages the pinned Kopia binary for the
  workspace storage initializer.
- `server` runs Coder under UID 1000 and provisions workspaces through the host
  Docker socket.
- `bootstrap` publishes templates from the image and manages the default
  workspace and graceful shutdown history.
- `offload` checks opted-in stopped workspaces. It reads bootstrap state and
  has access to workspace data and the repository configuration.

Only the server receives the Docker socket. The storage initializer obtains
the restore hook from the chosen template version and the Kopia executable
from the app's runtime directory. It restores under the same lock used by
the offload worker before dependent containers can start. Workspaces retain
their existing UUID-based storage paths.

Existing installations receive the new template versions through bootstrap.
Apply the new template explicitly to a stopped workspace. Restore any
archived workspace and turn its offload setting off before selecting a
template from before the offload feature.

The [workspace image workflow](https://github.com/EckPhi/coder-platform/actions/workflows/platform.yml)
publishes the fourteen workspace variants. To promote a new workspace image
set, put the workflow's `image-lock.json` in `template/` and include it in the
next runtime release. Update `VERSION` before publishing a new runtime
release and attach the runtime workflow's `release.json` to its GitHub
release. The store uses that digest for every runtime role.

See the [recovery guide](recovery.md) for Kopia setup and the disposable pilot.
