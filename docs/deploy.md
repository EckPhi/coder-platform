# Deploying prebuilt workspaces

On a successful [Coder platform run](https://github.com/EckPhi/coder-platform/actions),
download the artifact named `coder-platform-<commit>`. It contains the
native-image digest lock, a Coder CLI template archive, and a generated RunTipi
Compose file. Keep the artifact with the commit you plan to deploy. Each
workspace selects the digest matching its language, provisioner architecture,
and existing **Enable AI coding tools** setting.

For an isolated test installation, let the Coder provisioner read the private
GHCR package. On the RunTipi host, use a dedicated GHCR credential with read
access to the package and create `<coder app-data>/coder/.docker/config.json`
before starting the app. Use a Docker config with a direct `auth` entry for
`ghcr.io` so it works inside the provisioner container. Set owner to
`1000:1000` and permissions to `0600`. Keep the credential in your installation
secret backup. The embedded provisioner reads the file at
`/home/coder/.docker/config.json`. External provisioners need the same file at
that path. Validate registry access with a disposable workspace before rollout.

The [store's Coder app](https://github.com/EckPhi/mistborn-store/tree/main/apps/coder-dev)
provides the RunTipi metadata and installer form. In an isolated store checkout,
replace its generated `docker-compose.yml` with the artifact and update its
metadata revision. The artifact includes the bootstrap and templates, so
RunTipi can install it without reaching the private source repository. Use a
separate test Docker host because the current volume names are fixed.

Bootstrap publishes new template versions. Existing workspaces adopt them
when explicitly updated. Test a new workspace of each stack and an upgrade of
one representative workspace, checking IDE access, both AI image settings, and
stop/start persistence with the same workspace UUID. For rollback, select the
previous template version. Keep its artifacts and images available.

For a direct Coder CLI test, extract `coder-template.tar.gz` into an empty
directory and publish under a temporary template name. Pass the original
RunTipi app-data path on the Docker host and choose one of the four stacks.

```sh
coder templates push platform-pilot-python --directory ./pilot-template \
  --variable "data_root=$CODER_APP_DATA" --variable development_stack=python --yes
```

Run the manual Kopia drill before applying the prebuilt template to the live
`dev` workspace. See [recovery](recovery.md).
