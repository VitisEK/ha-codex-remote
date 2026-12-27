#!/usr/bin/env python3
"""Build a release candidate and tag only the exact image that passes the gate."""
import argparse
from pathlib import Path
import subprocess
import sys
import tempfile

from check_image import IMAGE_ID, inspect_image, scan


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release_tag", help="Local Docker tag for an approved release")
    parser.add_argument("--platform", choices=("linux/arm64", "linux/amd64"), default="linux/arm64")
    args = parser.parse_args()
    source = Path(__file__).resolve().parents[1] / "ha_codex_remote"
    try:
        with tempfile.TemporaryDirectory(prefix="ha-codex-build-") as directory:
            iid = Path(directory) / "image-id"
            subprocess.run(
                ["docker", "buildx", "build", "--pull", "--load",
                 "--platform", args.platform, "--iidfile", str(iid), str(source)],
                check=True,
            )
            image = iid.read_text().strip()
        if not IMAGE_ID.fullmatch(image) or inspect_image(image) != image:
            raise ValueError("Build did not identify one immutable local Docker image")
        result = scan(image)
        if result:
            return result
        subprocess.run(["docker", "image", "tag", "--", image, args.release_tag], check=True)
        if inspect_image(args.release_tag) != image:
            raise ValueError("The release tag does not resolve to the scanned image")
        print(f"RELEASE {args.release_tag} {image}")
        return 0
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as error:
        print(f"RELEASE BLOCKED: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
