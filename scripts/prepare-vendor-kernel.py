#!/usr/bin/env python3
"""Prepare the pinned A733 vendor kernel in an explicitly selected empty directory."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.request import urlopen


LINUX_DIR = Path(__file__).resolve().parents[1] / "linux"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_destination(destination):
    require(not destination.is_symlink(), "Destination must not be a symlink")
    if destination.exists():
        require(destination.is_dir(), "Destination must be a directory")
        require(not any(destination.iterdir()), "Destination must be empty")
    else:
        require(destination.parent.is_dir(), "Destination parent must already exist")


def load_manifest():
    manifest = json.loads((LINUX_DIR / "source-manifest.json").read_text())
    require(manifest["schema_version"] == 1, "Unsupported source manifest version")
    require(re.fullmatch(r"[0-9a-f]{40}", manifest["kernel"]["commit"]),
            "Kernel commit must be a full Git object ID")
    for item in [manifest["base_config"], *manifest["patches"]]:
        require(item["url"].startswith("https://"),
                f"Downloaded input must use HTTPS: {item['name']}")
    names = set()
    for item in [manifest["base_config"], *ordered_patches(manifest)]:
        name = item["name"]
        require(name not in ("", ".", "..") and Path(name).name == name,
                f"Invalid input filename: {name}")
        require(name not in names, f"Duplicate input filename: {name}")
        require(re.fullmatch(r"[0-9a-f]{64}", item["sha256"]),
                f"Invalid SHA256: {name}")
        require(0 < item["size"] <= 1024 * 1024, f"Input exceeds size limit: {name}")
        names.add(name)
    return manifest


def ordered_patches(manifest):
    return [*manifest["patches"], *manifest.get("local_patches", [])]


def verify_input(item, data):
    require(len(data) == item["size"], f"Size mismatch: {item['name']}")
    require(hashlib.sha256(data).hexdigest() == item["sha256"],
            f"SHA256 mismatch: {item['name']}")


def download_inputs(manifest):
    inputs = {}
    for item in [manifest["base_config"], *manifest["patches"]]:
        print(f"Verifying {item['name']}", flush=True)
        with urlopen(item["url"], timeout=30) as response:
            data = response.read(item["size"] + 1)
        verify_input(item, data)
        inputs[item["name"]] = data
    for item in manifest.get("local_patches", []):
        print(f"Verifying local patch {item['name']}", flush=True)
        data = (LINUX_DIR / "patches" / item["name"]).read_bytes()
        verify_input(item, data)
        inputs[item["name"]] = data
    return inputs


def git(destination, *args, capture=False):
    environment = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    return subprocess.run(["git", "-C", str(destination), *args], check=True,
                          env=environment, text=True, capture_output=capture)


def fetch_kernel(destination, kernel):
    git(destination, "init", "--quiet")
    git(destination, "remote", "add", "origin", kernel["url"])
    git(destination, "fetch", "--no-tags", "--depth=1", "origin", kernel["commit"])
    fetched = git(destination, "rev-parse", "FETCH_HEAD", capture=True).stdout.strip()
    require(fetched == kernel["commit"], "Fetched kernel commit does not match manifest")
    git(destination, "checkout", "--quiet", "--detach", fetched)


def write_new(path, data):
    with path.open("xb") as output:
        output.write(data)


def stage_inputs(destination, manifest, inputs, fragment):
    staged = destination / ".nerves-inputs"
    staged.mkdir()
    (staged / "patches").mkdir()
    write_new(staged / "armbian.config", inputs[manifest["base_config"]["name"]])
    write_new(staged / "nerves-headless.fragment", fragment)
    write_new(staged / "source-manifest.json",
              (json.dumps(manifest, indent=2) + "\n").encode())
    for patch in ordered_patches(manifest):
        write_new(staged / "patches" / patch["name"], inputs[patch["name"]])
    return staged


def apply_patches(destination, staged, patches):
    for patch in patches:
        path = str(staged / "patches" / patch["name"])
        print(f"Applying {patch['name']}", flush=True)
        git(destination, "apply", "--check", path)
        git(destination, "apply", path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--destination", type=Path, required=True,
                        help="new or empty source directory; parent must exist")
    parser.add_argument("--dry-run", action="store_true",
                        help="verify small downloads only; do not create or fetch the source tree")
    args = parser.parse_args()
    destination = args.destination.expanduser().absolute()
    check_destination(destination)
    manifest = load_manifest()
    fragment = (LINUX_DIR / "nerves-headless.fragment").read_bytes()
    inputs = download_inputs(manifest)
    if args.dry_run:
        print(f"Verified config and {len(ordered_patches(manifest))} patches. "
              f"Would prepare {manifest['kernel']['commit']} in {destination}.")
        print("No source fetch, patch application, configuration resolution or build performed.")
        return
    check_destination(destination)
    if not destination.exists():
        destination.mkdir()
    print(f"Fetching kernel into {destination}", flush=True)
    fetch_kernel(destination, manifest["kernel"])
    staged = stage_inputs(destination, manifest, inputs, fragment)
    apply_patches(destination, staged, ordered_patches(manifest))
    receipt = {"kernel_commit": manifest["kernel"]["commit"],
               "fragment_sha256": hashlib.sha256(fragment).hexdigest(),
               "applied_patches": [patch["name"] for patch in ordered_patches(manifest)],
               "local_patches": manifest.get("local_patches", [])}
    write_new(staged / "prepared.json", (json.dumps(receipt, indent=2) + "\n").encode())
    print(f"Prepared source and separate config inputs in {staged}.")
    print("No configuration resolution or build performed. Follow linux/README.md.")


if __name__ == "__main__":
    try:
        main()
    except (KeyError, OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"Preparation failed: {error}", file=sys.stderr)
        print("Existing work was not replaced. Any partial destination is left for inspection.",
              file=sys.stderr)
        sys.exit(1)
