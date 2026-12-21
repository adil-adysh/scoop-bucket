#!/usr/bin/env python3
"""Generate a Scoop manifest from verified audio.cpp GitHub release assets."""
import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

RELEASES_API = "https://api.github.com/repos/0xShug0/audio.cpp/releases"
API = RELEASES_API + "/latest"
ASSET_HOST = "https://github.com/0xShug0/audio.cpp/releases/download/"
VERSION = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
SHA = re.compile(r"^sha256:([a-fA-F0-9]{64})$")


def select_latest_stable_release(releases):
    """Select the highest semver non-draft, non-prerelease vX.Y.Z release."""
    best = None
    for release in releases:
        if not isinstance(release, dict) or release.get("draft") or release.get("prerelease"):
            continue
        match = VERSION.fullmatch(release.get("tag_name") or "")
        if not match:
            continue
        key = tuple(int(part) for part in match.groups())
        if best is None or key > best[0]:
            best = (key, release)
    if best is None:
        raise ValueError("No stable vX.Y.Z release found")
    return best[1]


def create_manifest(release):
    tag = release.get("tag_name", "")
    if not VERSION.fullmatch(tag) or release.get("draft") or release.get("prerelease"):
        raise ValueError("Latest release is not a stable vX.Y.Z release")
    version = tag[1:]
    files = (
        f"audio-{tag}-bin-windows-x64-cuda13.3.zip",
        f"audio-{tag}-cudart-windows-x64-cuda13.3.zip",
    )
    assets = {asset.get("name"): asset for asset in release.get("assets", [])}
    urls, hashes = [], []
    for filename in files:
        if filename not in assets:
            raise ValueError(f"Missing release asset: {filename}")
        asset = assets[filename]
        url = asset.get("browser_download_url", "")
        if url != ASSET_HOST + tag + "/" + filename:
            raise ValueError(f"Unexpected release URL for {filename}: {url}")
        match = SHA.fullmatch(asset.get("digest") or "")
        if not match:
            raise ValueError(f"Missing SHA256 release asset digest for {filename}")
        urls.append(url)
        hashes.append(match.group(1).lower())
    return {
        "version": version,
        "description": "Native C++ audio inference engine with NVIDIA CUDA 13.3",
        "homepage": "https://github.com/0xShug0/audio.cpp",
        "license": "Apache-2.0",
        "architecture": {"64bit": {"url": urls, "hash": hashes}},
        "bin": ["audiocpp_cli.exe", "audiocpp_server.exe"],
        "checkver": {"url": API, "jsonpath": "$.tag_name", "regex": "v([0-9]+\\.[0-9]+\\.[0-9]+)"},
        "notes": [
            "Requires an NVIDIA GPU and compatible driver; CUDA DLLs are bundled.",
            "Keep GGUF models outside Scoop's versioned app directory.",
            "Launch WebUI with audiocpp_server --ui --ui-management --backend cuda."
        ],
    }


def verify_archives(manifest):
    arch = manifest["architecture"]["64bit"]
    required_files = (
        {*manifest["bin"], "ggml-cuda.dll"},
        {"cudart64_13.dll", "cublas64_13.dll", "cublasLt64_13.dll", "cufft64_12.dll"},
    )
    for url, expected_hash, required in zip(arch["url"], arch["hash"], required_files):
        digest = hashlib.sha256()
        with tempfile.TemporaryFile() as archive:
            with urllib.request.urlopen(url, timeout=60) as response:
                while chunk := response.read(1024 * 1024):
                    digest.update(chunk)
                    archive.write(chunk)
            if digest.hexdigest() != expected_hash:
                raise ValueError(f"SHA256 mismatch for {url}")
            with zipfile.ZipFile(archive) as contents:
                missing = required.difference(contents.namelist())
                if missing:
                    raise ValueError(f"Missing root files in {url}: {sorted(missing)}")
        print(f"Verified SHA256 and layout: {url.rsplit('/', 1)[-1]}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="bucket/audio-cpp-cuda.json")
    parser.add_argument("--tag", help="Generate a manifest for a specific stable release")
    args = parser.parse_args()
    if args.tag and not VERSION.fullmatch(args.tag):
        parser.error("--tag must be a stable vX.Y.Z tag")
    release_url = f"{RELEASES_API}/tags/{args.tag}" if args.tag else f"{RELEASES_API}?per_page=30"
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "scoop-bucket-audio-cpp-updater",
    }
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(release_url, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as response:
        payload = json.load(response)
    release = payload if args.tag else select_latest_stable_release(payload)
    manifest = create_manifest(release)
    target = Path(args.output)
    if target.exists():
        existing = json.loads(target.read_text(encoding="utf-8"))
        old = existing.get("version", "0.0.0")
        if tuple(map(int, manifest["version"].split("."))) < tuple(map(int, old.split("."))):
            raise ValueError("Refusing version downgrade")
    target.parent.mkdir(parents=True, exist_ok=True)
    new_text = json.dumps(manifest, indent=4) + "\n"
    if target.exists() and target.read_text(encoding="utf-8") == new_text:
        print("Manifest already current")
        return
    verify_archives(manifest)
    target.with_suffix(".json.tmp").write_text(new_text, encoding="utf-8")
    target.with_suffix(".json.tmp").replace(target)
    print(f"Updated {target} to {manifest['version']}")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError) as exc:
        print(f"Update failed: {exc}", file=sys.stderr)
        sys.exit(1)
