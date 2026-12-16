"""Assemble the image lock after all native platform jobs pass."""
import argparse
import json
from pathlib import Path
import re

TARGETS = {
    f"{stack}-{arch}-{flavor}"
    for stack in ("general", "python", "rust", "flutter")
    for arch in (("amd64",) if stack == "flutter" else ("amd64", "arm64"))
    for flavor in ("core", "ai")
}


def assemble(directory, repository, commit):
    files = {path.stem: path for path in directory.glob("*.txt")}
    if files.keys() != TARGETS:
        raise ValueError(f"Image matrix mismatch. Missing: {sorted(TARGETS - files.keys())}. "
                         f"Unexpected: {sorted(files.keys() - TARGETS)}.")
    images = {}
    for variant, path in sorted(files.items()):
        digest = path.read_text().strip()
        if not re.fullmatch(r"sha256:[a-f0-9]{64}", digest):
            raise ValueError(f"{variant}: missing or invalid manifest digest")
        images[variant] = f"ghcr.io/{repository}/workspace@{digest}"
    return {"schema": 1, "commit": commit, "images": images}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("repository")
    parser.add_argument("commit")
    args = parser.parse_args()
    print(json.dumps(assemble(args.directory, args.repository.lower(), args.commit), indent=2))
