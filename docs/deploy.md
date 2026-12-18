# Deploying Coder Platform

The [runtime release](https://github.com/EckPhi/coder-platform/releases) publishes
one digest for Linux AMD64 and ARM64. Its image contains Coder, the bootstrap,
the Kopia binary, the offload worker, and the Terraform templates with a
workspace image lock. The published GHCR package also holds the separately
versioned workspace image tags.

[The RunTipi store](https://github.com/EckPhi/mistborn-store/tree/main/apps/coder-dev)
pins the runtime release and provides the routing, settings, state, volume
mounts and PostgreSQL service. The same image runs in two roles:

- `server` prepares app-data and volume permissions, stages Kopia, and
  supervises Coder and bootstrap. Coder runs under UID 1000 with Docker group
  access. Bootstrap publishes the templates and handles graceful workspace
  shutdown and resume. Readiness requires the API and bootstrap. On shutdown
  the supervisor waits for bootstrap before signaling Coder.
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

The hourly dependency workflow uses Renovate to track Coder, Kopia, workspace
base images, tool versions, and Terraform dependencies. Configure the
repository's `RENOVATE_TOKEN` with a repository-scoped GitHub App or fine-grained
PAT that can open and update pull requests and trigger PR CI. Require the Coder
runtime workflow checks in the default-branch ruleset so eligible dependency
PRs can merge only after checks pass. PostgreSQL stays under RunTipi maintenance, with major upgrades handled manually.

The release workflow builds the workspace matrix and embeds the resulting
digests in both runtime builds. It runs the disposable offload-and-restore pilot
on each architecture before publishing a release and manifest. RunTipi consumes
the release through the store. See the [recovery guide](recovery.md) for Kopia
setup and the disposable pilot.
