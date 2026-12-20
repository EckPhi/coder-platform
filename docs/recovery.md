# Backup and recovery

Install the [Kopia RunTipi app](https://github.com/EckPhi/mistborn-store/tree/main/apps/kopia)
on the Coder host and connect it to an encrypted repository on separate storage.
Kopia mounts `coder-dev-workspaces` read-only under `/data/workspaces` and uses
`/restore` for staging. Store the repository password and remote credentials
off-host. Schedule regular backups of `/data/workspaces`. For a recovery point
with no workspace writers, stop the relevant workspaces and wait for their
stop builds to finish before snapshotting.

## Backup and staged restore

Run the helper on the RunTipi host with Docker and `jq`. Use the actual Kopia
container name. For a full recovery
point, keep all workspaces stopped while you create the workspace snapshot and
a matching RunTipi backup of Coder. Prevent workspace starts and template/user
changes during the backup window. RunTipi holds PostgreSQL, provisioner state,
bootstrap files and installer settings. Record the backup identifier, template
commit, workspace UUIDs, timestamp and Kopia manifest ID together. Save rootless
Docker application data separately via application-level exports if those
containers hold databases or other persistent state. Package and build caches
can be recreated.

```sh
umask 077
scripts/kopia-workspace.sh "$KOPIA_CONTAINER" backup --stopped > backup.json
backup_id=$(jq -er 'select(.incomplete == null) | .id' backup.json)
backup_root=$(jq -er 'select(.incomplete == null) | .rootEntry.obj' backup.json)
docker exec "$KOPIA_CONTAINER" kopia snapshot verify --verify-files-percent=100 "$backup_id"
scripts/kopia-workspace.sh "$KOPIA_CONTAINER" restore "$backup_root" "$WORKSPACE_UUID"
```

The `--stopped` argument is an operator assertion. Confirm the stop build in
Coder before passing it. The helper rejects snapshots that report read errors. The restore prints a unique staging path. Inspect the
staged source and home files, including uncommitted changes, Git metadata,
symlinks, executable bits, and ownership. Keep the staging volume private.

For host recovery, use a fresh, isolated RunTipi host. Restore the matching
control-plane backup, installation secrets, and registry access, and prevent
workspace starts during import. Connect Kopia to the existing repository. With
Coder stopped, populate the empty `coder-dev-workspaces` volume from the
verified staging trees, preserving ownership, symlinks, permissions, UUID
directories and migration markers. Recover any separate Docker app data before
starting its services. Then start Coder, confirm the expected templates and
workspace IDs, and start a representative workspace to validate agent access
and restored files. Keep the original backup until that validation passes.

## Manual archive pilot

1. Choose one disposable workspace. Add an uncommitted file, a symlink, and a
   test file under home with mode 0600. Record its UUID. Stop it and suspend
   any autostart for the drill.
2. Take a pinned archive, verify every archived file, and restore into a fresh
   staging directory.

   ```sh
   umask 077
   scripts/kopia-workspace.sh "$KOPIA_CONTAINER" archive "$WORKSPACE_UUID" --stopped > archive.json
   archive_id=$(jq -er 'select(.incomplete == null) | .id' archive.json)
   archive_root=$(jq -er 'select(.incomplete == null) | .rootEntry.obj' archive.json)
   docker exec "$KOPIA_CONTAINER" kopia snapshot verify --verify-files-percent=100 "$archive_id"
   scripts/kopia-workspace.sh "$KOPIA_CONTAINER" restore "$archive_root"
   ```

3. Compare the staged tree with the stopped workspace. Record snapshot and
   restore times, stored and restored sizes, and the snapshot manifest ID and
   root object ID. Verify both contents and metadata. The archive pin keeps the
   snapshot available beyond normal rolling retention.
4. For the cold-start exercise, use an isolated test host or disposable copy
   of the workspace storage. Restore the staged tree into the original UUID
   path and confirm Coder can start the workspace and read the files. Keep
   the live workspace volume in place during the pilot.

`tests/kopia-drill.sh` exercises both backup types and restores real files with
Kopia in Docker, using disposable volumes. It verifies all snapshot contents,
checks permissions and symlinks, then copies the staged archive into a fresh
volume and reads it as UID 1000. Run that drill before the platform
rollout.
## Automatic workspace offloading

On supported RunTipi releases, Coder Platform can move stopped workspace home and source to an off-host
Kopia repository. The app setting **Enable workspace archive offloading** and
the Coder parameter **Archive this workspace when inactive** both default off.
Update a workspace to the new template, enable its parameter, start it once,
then stop it. A workspace must have been both stopped and unused for the
configured interval (default seven days). The worker checks every five
minutes. Workspaces that are running, starting, or on an older template
version are ineligible.

For RunTipi installs, fill in the Coder app's offload S3 fields while the
offload switch is still off. Supply a dedicated bucket prefix, a static access
key and secret, and the Kopia password. For S3-compatible storage, specify the
HTTPS hostname and optional port and set the region as required. Enable
**Initialize a new offload repository** only for an unused prefix. The worker
connects on startup and logs `Kopia S3 repository is ready.` when it saves
the configuration. Setup failures report which Kopia step failed and a
recognized S3 code or connection error when available. Worker logs omit raw
provider responses, request URLs and credentials. The worker retains an
existing connection, including one
previously configured with the Kopia CLI. Restore requires the same connection
and password as the archive. Keep `offload/` and its credentials backed up.

For other backends or installations without the RunTipi form, use the manual
setup below.

First create a root-owned password file at
`<Coder app-data>/offload/password` with mode 0600. Configure a native Kopia
backend such as S3-compatible storage, with capacity for pinned archives.
Use an off-host bucket or prefix dedicated to offloading. Regular snapshots
from the separate Kopia app remain part of the backup plan. From the Coder
app's Compose directory, run the following with the appropriate environment
and backend arguments for your repository:

```sh
docker compose exec coder-dev-offload sh -ec '
  export KOPIA_CONFIG_PATH=/offload/repository.config
  export KOPIA_PASSWORD="$(cat /offload/password)"
  exec kopia "$@"
' sh repository connect s3 --bucket YOUR-BUCKET --prefix coder-offload/
```

Use `repository create` for a new repository. Keep the password, connection
file and `offload/state` records in your control-plane backup and store the
repository credentials off-host. If the Coder API session expires, restart
the app to refresh its bootstrap credentials. In the regular Kopia app's
policy, exclude the top-level `.offload` scratch directory from snapshots of
`/data/workspaces`.

Before reclaiming local space, the worker pins the archive, verifies its
contents from a fresh cache, rechecks the stopped build, and records the
remote reference durably. A failed backup or verification leaves workspace
files in place. Starting the workspace restores it into staging and mounts
the restored directories before the agent launches. A failed restore stops
the build and can be retried after repository access is fixed. Keep enough
free disk for the downloaded archive and extracted data during restoration.
Disabling new offloads still permits restores. Restore and opt out of every
offloaded workspace before rolling back to a template without offload support.

Archives use a tar stream inside the Kopia snapshot to preserve ownership,
modes, hardlinks, extended attributes and ACLs. Files tar cannot capture,
such as stale sockets, defer eviction. Cache volumes and rootless Docker
volumes have their own lifecycle. Archived snapshots remain pinned after
restore. Remove a pin only after checking that no `offload/state` record
references that snapshot and any required backup retention is covered.
