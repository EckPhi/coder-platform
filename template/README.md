# Coder templates

The same Terraform template serves the General, Python, Rust and Flutter stacks.
Set `development_stack` when publishing. Copy the build's `image-lock.json`
into this directory first. Coder selects a digest by stack, provisioner
architecture and the workspace's saved AI tools setting. The image build
context is only used by CI. See the [deployment guide](../docs/deploy.md).
