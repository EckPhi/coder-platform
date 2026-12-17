# Coder Platform

Prebuilt workspace images, Coder templates, bootstrap, and Kopia recovery tools
for the [Mistborn RunTipi store](https://github.com/EckPhi/mistborn-store).
The workspace images retain the IDE integrations, shell tools, language
toolchains, and optional AI agents from the store's Coder app. The templates
retain the rootless Docker sidecar and UUID-keyed workspace storage.

| Image target | Linux architectures |
| --- | --- |
| General | AMD64, ARM64 |
| Python | AMD64, ARM64 |
| Rust | AMD64, ARM64 |
| Flutter | AMD64 |

Each target and architecture has an AI-enabled image and a core image. CI
smoke-tests each build before pushing it to the private GitHub Container Registry.
A successful workspace build produces the
image lock. The separate runtime workflow packages the selected lock, bootstrap,
offload worker and restore hook in a custom, multi-architecture Coder image.

- [Builds and deployment](docs/deploy.md)
- [Backups, recovery, and the manual archive pilot](docs/recovery.md)
