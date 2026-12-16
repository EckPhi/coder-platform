"""Bundle the prebuilt template and bootstrap for the RunTipi installer."""
import argparse
import base64
import gzip
import io
from pathlib import Path
import tarfile

ROOT = Path(__file__).resolve().parents[1]


def render():
    lock = ROOT / "template/image-lock.json"
    files = sorted((ROOT / "bootstrap").glob("*.py")) + [
        ROOT / "bootstrap/server.sh",
        lock,
        ROOT / "template/.terraformignore",
        ROOT / "template/.terraform.lock.hcl",
        ROOT / "template/storage-migrate.sh",
        *sorted((ROOT / "template").glob("*.tf")),
    ]
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w", format=tarfile.USTAR_FORMAT) as archive:
        for path in files:
            data = path.read_bytes()
            info = tarfile.TarInfo(str(path.relative_to(ROOT)))
            info.size = len(data)
            info.mode = 0o755 if path.suffix == ".sh" else 0o644
            archive.addfile(info, io.BytesIO(data))
    compressed = io.BytesIO()
    with gzip.GzipFile(filename="", fileobj=compressed, mode="wb", mtime=0) as writer:
        writer.write(stream.getvalue())
    bundle = base64.b64encode(compressed.getvalue()).decode()
    return (ROOT / "docs/coder.runtipi.template.yml").read_text().replace("@BUNDLE@", bundle)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.write_text(render())
