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
rollout. Automatic local-file eviction is a later phase, after testing operator
recovery and designing a start/restore interlock.
