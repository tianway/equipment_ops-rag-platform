import argparse
import hashlib
import json
import urllib.request
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--manifest",
        type=Path,
        default=Path("tests/fixtures/parse_quality/public_manual_sources.json"),
    )
    parser.add_argument("--output-dir", type=Path, default=Path(".cache/manuals"))
    args = parser.parse_args()

    sources = json.loads(args.manifest.read_text(encoding="utf-8"))
    args.output_dir.mkdir(parents=True, exist_ok=True)
    for source in sources:
        destination = args.output_dir / source["local_filename"]
        if not destination.exists() or _sha256(destination) != source["sha256"]:
            temporary = destination.with_suffix(".download")
            try:
                urllib.request.urlretrieve(source["url"], temporary)
                if _sha256(temporary) != source["sha256"]:
                    raise RuntimeError(f"hash mismatch for {source['source_id']}")
                temporary.replace(destination)
            finally:
                temporary.unlink(missing_ok=True)
        print(f"{source['source_id']} {destination} {source['sha256']}")
    return 0


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        while chunk := source.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


if __name__ == "__main__":
    raise SystemExit(main())
