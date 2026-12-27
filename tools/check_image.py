#!/usr/bin/env python3
"""Gate an add-on release on a scan of its immutable local Docker image."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

SCANNER = (
    "ghcr.io/aquasecurity/trivy@"
    "sha256:6c905f47039ccead7e05e9c452b9a880e02d5a410d7eb6b70fa71fd9f7f54a36"
)
IMAGE_ID = re.compile(r"sha256:[a-f0-9]{64}")
EXPECTED_OS = {"chromium", "nginx", "openssl"}
EXPECTED_NPM = {"@openai/codex", "@playwright/mcp", "playwright-core"}


def inspect_image(ref):
    return subprocess.check_output(
        ["docker", "image", "inspect", "--format", "{{.Id}}", "--", ref], text=True,
    ).strip()


def evaluate(report):
    results = report.get("Results")
    os_name = report.get("Metadata", {}).get("OS", {}).get("Family")
    if os_name != "debian" or not isinstance(results, list):
        raise ValueError("Missing supported Debian inventory")
    for package_class, expected in (("os-pkgs", EXPECTED_OS), ("lang-pkgs", EXPECTED_NPM)):
        names = {package["Name"] for row in results if row.get("Class") == package_class
                 for package in row.get("Packages") or ()}
        if missing := expected - names:
            raise ValueError("Scanner missed expected packages: " + ", ".join(sorted(missing)))
    blocking = set()
    advisory = set()
    for row in results:
        for vuln in row.get("Vulnerabilities") or ():
            severity = vuln["Severity"]
            if severity not in ("CRITICAL", "HIGH"):
                continue
            fixed = (vuln.get("FixedVersion") or "").strip()
            finding = (severity, vuln["VulnerabilityID"], vuln["PkgName"],
                       vuln["InstalledVersion"], fixed)
            (blocking if severity == "CRITICAL" or fixed else advisory).add(finding)
    return sorted(blocking), sorted(advisory)


def scan(ref):
    image = inspect_image(ref)
    if not IMAGE_ID.fullmatch(image):
        raise ValueError("Docker did not resolve exactly one local image ID")
    with tempfile.TemporaryDirectory(prefix="ha-codex-scan-") as directory:
        archive = Path(directory) / "image.tar"
        subprocess.run(["docker", "image", "save", "-o", str(archive), image], check=True)
        archive.chmod(0o444)
        # The uncompressed vulnerability DB can exceed 1 GiB. Keep temporary
        # scanner writes on disk under the host-private TemporaryDirectory.
        scratch = Path(directory) / "scanner-work"
        scratch.mkdir(mode=0o700)
        uid, gid = os.getuid(), os.getgid()
        if uid == 0:
            uid = gid = 65534
            os.chown(scratch, uid, gid)
        scanned = subprocess.run(
            ["docker", "run", "--rm", "--read-only", "--cap-drop=ALL",
             "--security-opt=no-new-privileges", "--user", f"{uid}:{gid}",
             "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=64m,mode=1777",
             "--mount", f"type=bind,src={scratch},dst=/scan-work",
             "--env", "TMPDIR=/scan-work",
             "--mount", f"type=bind,src={archive},dst=/scan/image.tar,readonly",
             SCANNER, "image", "--input", "/scan/image.tar",
             "--cache-dir", "/scan-work/cache", "--scanners", "vuln",
             "--format", "json", "--list-all-pkgs", "--severity", "HIGH,CRITICAL",
             "--exit-on-eol", "24", "--ignorefile", "/dev/null", "--offline-scan",
             "--disable-telemetry", "--skip-version-check", "--no-progress", "--timeout", "8m"],
            check=True, stdout=subprocess.PIPE, text=True, timeout=540,
        )
        report = json.loads(scanned.stdout)
        scanner_id = report.get("Metadata", {}).get("ImageID")
        if scanner_id and scanner_id != image:
            raise ValueError("Scanner image ID differs from the selected local image")
        blocking, advisory = evaluate(report)
    for result, findings in (("BLOCK", blocking), ("ADVISORY", advisory)):
        for severity, ident, package, version, fixed in findings:
            print(f"{result} {severity} {ident} {package} {version} fix={fixed or 'unavailable'}")
    print(f"IMAGE {image} | blocking={len(blocking)} advisory={len(advisory)}")
    if blocking:
        return 23
    print(f"PASS {image}")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", help="Local Docker image ID or reference")
    args = parser.parse_args()
    try:
        return scan(args.image)
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as error:
        print(f"SCAN FAILED: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
