#!/usr/bin/env python3
"""Generate and update the Scoop manifest for PrismML llama.cpp (Windows x64 CUDA 13.3)."""

from __future__ import annotations

import argparse
from collections import namedtuple
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import urllib.request
import zipfile

OWNER = "PrismML-Eng"
REPO = "llama.cpp"
RELEASES_API = f"https://api.github.com/repos/{OWNER}/{REPO}/releases"
LATEST_RELEASE_API = f"{RELEASES_API}/latest"
ASSET_HOST = f"https://github.com/{OWNER}/{REPO}/releases/download/"

CUDA_VARIANT = "13.3"
ARCH = "x64"
TARGET_MANIFEST_NAME = "llama-cpp-prism-cuda.json"

TAG_PATTERN = re.compile(r"^prism-(b(\d+)-([0-9a-f]{7,}))$", flags=re.ASCII)
VERSION_PATTERN = re.compile(r"^b(\d+)-([0-9a-f]{7,})$", flags=re.ASCII)
SHA_PATTERN = re.compile(r"^sha256:([a-fA-F0-9]{64})$", flags=re.ASCII)

REQUIRED_CORE_EXES = (
    "llama-cli.exe",
    "llama-server.exe",
    "llama-bench.exe",
    "llama-quantize.exe",
    "llama-perplexity.exe",
    "llama-imatrix.exe",
    "llama-tokenize.exe",
    "llama-embedding.exe",
    "llama.exe",
)
REQUIRED_BIN_DLLS = (
    "ggml.dll",
    "ggml-base.dll",
    "ggml-cuda.dll",
    "llama.dll",
)
REQUIRED_CUDART_DLLS = (
    "cudart64_13.dll",
    "cublas64_13.dll",
    "cublasLt64_13.dll",
)

DEFAULT_BIN_EXES = (
    "ggml-rpc-server.exe",
    "llama-batched-bench.exe",
    "llama-batched.exe",
    "llama-bench.exe",
    "llama-cli.exe",
    "llama-completion.exe",
    "llama-debug.exe",
    "llama-diffusion-cli.exe",
    "llama-embedding.exe",
    "llama-eval-callback.exe",
    "llama-finetune.exe",
    "llama-fit-params.exe",
    "llama-gemma3-cli.exe",
    "llama-gen-docs.exe",
    "llama-gguf-hash.exe",
    "llama-gguf-split.exe",
    "llama-gguf.exe",
    "llama-idle.exe",
    "llama-imatrix.exe",
    "llama-kv-mean-center.exe",
    "llama-llava-cli.exe",
    "llama-lookahead.exe",
    "llama-lookup-create.exe",
    "llama-lookup-merge.exe",
    "llama-lookup-stats.exe",
    "llama-lookup.exe",
    "llama-minicpmv-cli.exe",
    "llama-mtmd-cli.exe",
    "llama-mtmd-debug.exe",
    "llama-mtp-export.exe",
    "llama-parallel.exe",
    "llama-passkey.exe",
    "llama-perplexity.exe",
    "llama-quantize.exe",
    "llama-qwen2vl-cli.exe",
    "llama-results.exe",
    "llama-retrieval.exe",
    "llama-rs-rollback-multi.exe",
    "llama-rs-rollback.exe",
    "llama-server.exe",
    "llama-simple-chat.exe",
    "llama-simple.exe",
    "llama-speculative-simple.exe",
    "llama-speculative.exe",
    "llama-tokenize.exe",
    "llama-tts.exe",
    "llama.exe",
)

UpdateStatus = namedtuple(
    "UpdateStatus", ["update_available", "current_version", "latest_version"]
)


def exe_to_alias(exe_name: str) -> str:
    """Map an upstream PrismML executable name to a namespaced llama-prism* Scoop alias."""
    if "/" in exe_name or "\\" in exe_name or not exe_name.lower().endswith(".exe"):
        raise ValueError(f"Invalid root executable name: {exe_name}")
    if exe_name == "llama.exe":
        return "llama-prism"
    stem = exe_name[:-4]
    if stem.startswith("llama-"):
        return "llama-prism-" + stem[len("llama-") :]
    if stem.startswith("ggml-"):
        return "llama-prism-" + stem[len("ggml-") :]
    return "llama-prism-" + stem


def build_bin_entries(exe_names) -> list[list[str]]:
    """Build deterministic Scoop [exe, alias] pairs without unaliased collisions."""
    entries: list[list[str]] = []
    seen_aliases: set[str] = set()
    for exe in sorted(set(exe_names)):
        alias = exe_to_alias(exe)
        if not alias.startswith("llama-prism"):
            raise ValueError(f"Alias must be namespaced with llama-prism: {alias}")
        if alias in seen_aliases:
            raise ValueError(f"Duplicate Scoop alias generated: {alias}")
        seen_aliases.add(alias)
        entries.append([exe, alias])
    return entries


def parse_tag(tag: str) -> tuple[str, int, str]:
    """Parse a PrismML release tag like prism-b12232-f702476."""
    if not isinstance(tag, str):
        raise ValueError(f"Invalid release tag type: {type(tag).__name__}")
    match = TAG_PATTERN.fullmatch(tag)
    if not match:
        raise ValueError(
            f"Release tag '{tag}' does not match expected PrismML format 'prism-b<build>-<sha>'"
        )
    return match.group(1), int(match.group(2)), match.group(3)


def parse_version(version: str) -> tuple[int, str]:
    """Parse a manifest version string like b12232-f702476."""
    if not isinstance(version, str):
        raise ValueError(f"Invalid version type: {type(version).__name__}")
    match = VERSION_PATTERN.fullmatch(version)
    if not match:
        raise ValueError(
            f"Version '{version}' does not match expected format 'b<build>-<sha>'"
        )
    return int(match.group(1)), match.group(2)


def check_version_order(current_version: str, new_version: str) -> bool:
    """Reject build-number downgrades and return True if new_version differs/advances."""
    cur_build, cur_sha = parse_version(current_version)
    new_build, new_sha = parse_version(new_version)
    if new_build < cur_build:
        raise ValueError(
            f"Release version {new_version} is a downgrade from current version {current_version}"
        )
    return (new_build, new_sha) != (cur_build, cur_sha)


def default_json_fetcher(url: str, timeout: int = 30) -> dict:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "scoop-bucket-llama-cpp-prism-updater/1.0",
    }
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.load(response)


def default_stream_downloader(url: str, dest_file, timeout: int = 120) -> str:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "scoop-bucket-llama-cpp-prism-updater/1.0"},
    )
    digest = hashlib.sha256()
    with urllib.request.urlopen(req, timeout=timeout) as response:
        while chunk := response.read(1024 * 1024):
            digest.update(chunk)
            dest_file.write(chunk)
    return digest.hexdigest().lower()


def create_manifest(release: dict, bin_entries: list[list[str]] | None = None) -> dict:
    """Construct and validate a Scoop manifest from a PrismML GitHub release payload."""
    if release.get("draft") is True or release.get("prerelease") is True:
        raise ValueError("Latest release is not a stable release")

    tag = release.get("tag_name", "")
    version, _build_num, _commit_sha = parse_tag(tag)

    expected_files = (
        f"llama-prism-{version}-bin-win-cuda-{CUDA_VARIANT}-{ARCH}.zip",
        f"cudart-llama-bin-win-cuda-{CUDA_VARIANT}-{ARCH}.zip",
    )
    assets = {asset.get("name"): asset for asset in release.get("assets", [])}
    urls: list[str] = []
    hashes: list[str] = []
    for filename in expected_files:
        if filename not in assets:
            raise ValueError(f"Missing release asset: {filename}")
        asset = assets[filename]
        url = asset.get("browser_download_url", "")
        expected_url = ASSET_HOST + tag + "/" + filename
        if url != expected_url:
            raise ValueError(f"Unexpected release URL for {filename}: {url}")
        match = SHA_PATTERN.fullmatch(asset.get("digest") or "")
        if not match:
            raise ValueError(f"Missing SHA256 release asset digest for {filename}")
        urls.append(url)
        hashes.append(match.group(1).lower())

    resolved_bin = bin_entries if bin_entries is not None else build_bin_entries(DEFAULT_BIN_EXES)

    return {
        "version": version,
        "description": (
            "PrismML fork of llama.cpp with PTQ1_0/PQ2_0 ternary quantization support "
            f"and NVIDIA CUDA {CUDA_VARIANT}"
        ),
        "homepage": f"https://github.com/{OWNER}/{REPO}",
        "license": "MIT",
        "architecture": {
            "64bit": {
                "url": urls,
                "hash": hashes,
            }
        },
        "bin": resolved_bin,
        "persist": "models",
        "checkver": {
            "url": LATEST_RELEASE_API,
            "jsonpath": (
                "$.assets[?(@.name =~ /^llama-prism-b\\d+-[0-9a-f]+-bin-win-cuda-"
                + re.escape(CUDA_VARIANT)
                + "-"
                + ARCH
                + "\\.zip$/)].browser_download_url"
            ),
            "regex": "download/prism-(?<version>b\\d+-[0-9a-f]+)/",
        },
        "autoupdate": {
            "architecture": {
                "64bit": {
                    "url": [
                        f"{ASSET_HOST}prism-$version/llama-prism-$version-bin-win-cuda-{CUDA_VARIANT}-{ARCH}.zip",
                        f"{ASSET_HOST}prism-$version/cudart-llama-bin-win-cuda-{CUDA_VARIANT}-{ARCH}.zip",
                    ],
                    "hash": [
                        {
                            "url": f"{RELEASES_API}/tags/prism-$version",
                            "jsonpath": f"$.assets[?(@.name == 'llama-prism-$version-bin-win-cuda-{CUDA_VARIANT}-{ARCH}.zip')].digest",
                            "regex": "sha256:([a-fA-F0-9]{64})",
                        },
                        {
                            "url": f"{RELEASES_API}/tags/prism-$version",
                            "jsonpath": f"$.assets[?(@.name == 'cudart-llama-bin-win-cuda-{CUDA_VARIANT}-{ARCH}.zip')].digest",
                            "regex": "sha256:([a-fA-F0-9]{64})",
                        },
                    ],
                }
            }
        },
        "notes": [
            f"Requires an NVIDIA GPU and driver supporting CUDA {CUDA_VARIANT}; CUDA runtime DLLs are bundled.",
            "All executables are exposed exclusively as llama-prism* aliases so standard llama.cpp remains unaffected.",
            "Check GPU devices with: llama-prism-cli --list-devices",
        ],
    }


def _validate_flat_zip_entries(names: list[str], url: str) -> set[str]:
    entry_set: set[str] = set()
    for name in names:
        if "/" in name or "\\" in name or ".." in name or not name:
            raise ValueError(f"Archive {url} contains non-root or unsafe path: {name}")
        entry_set.add(name)
    return entry_set


def verify_archives(manifest: dict, downloader=None) -> list[list[str]]:
    """Download, SHA-256 verify, and inspect the paired binary and CUDA runtime zips."""
    if downloader is None:
        downloader = default_stream_downloader

    arch = manifest["architecture"]["64bit"]
    urls = arch["url"]
    hashes = arch["hash"]
    if len(urls) != 2 or len(hashes) != 2:
        raise ValueError("Manifest must contain exactly two paired 64bit URLs and hashes")

    archive_entries: list[set[str]] = []
    for url, expected_hash in zip(urls, hashes):
        with tempfile.TemporaryFile() as archive_file:
            actual_hash = downloader(url, archive_file)
            if actual_hash != expected_hash.lower():
                raise ValueError(
                    f"SHA256 mismatch for {url}: expected {expected_hash.lower()}, got {actual_hash}"
                )
            archive_file.seek(0)
            with zipfile.ZipFile(archive_file) as zf:
                entries = _validate_flat_zip_entries(zf.namelist(), url)
                archive_entries.append(entries)
        print(f"Verified SHA256 and layout: {url.rsplit('/', 1)[-1]}")

    bin_entries_set, cudart_entries_set = archive_entries

    overlap = bin_entries_set.intersection(cudart_entries_set)
    if overlap:
        raise ValueError(f"Overlapping files between binary and cudart archives: {sorted(overlap)}")

    missing_bin = set(REQUIRED_CORE_EXES).union(REQUIRED_BIN_DLLS).difference(bin_entries_set)
    if missing_bin:
        raise ValueError(f"Missing required files in binary archive: {sorted(missing_bin)}")

    missing_cudart = set(REQUIRED_CUDART_DLLS).difference(cudart_entries_set)
    if missing_cudart:
        raise ValueError(f"Missing required DLLs in cudart archive: {sorted(missing_cudart)}")

    discovered_exes = [name for name in bin_entries_set if name.lower().endswith(".exe")]
    return build_bin_entries(discovered_exes)


def _check_manifest_path(manifest_path: Path) -> None:
    if manifest_path.name != TARGET_MANIFEST_NAME:
        raise ValueError(
            f"Updater only supports modifying {TARGET_MANIFEST_NAME}, refusing {manifest_path}"
        )


def _atomic_write_text(target: Path, content: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    temp_file = tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=target.parent,
        prefix=f"{target.stem}-tmp-",
        delete=False,
        newline="\n",
    )
    temp_path = Path(temp_file.name)
    try:
        temp_file.write(content)
        temp_file.flush()
        os.fsync(temp_file.fileno())
        temp_file.close()
        os.replace(temp_path, target)
    except Exception:
        try:
            temp_file.close()
        except OSError:
            pass
        if temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                pass
        raise


def check_update_available(
    manifest_path: str | Path, json_fetcher=None
) -> UpdateStatus:
    """Check whether a newer valid PrismML release is available without modifying disk."""
    target = Path(manifest_path)
    _check_manifest_path(target)
    if json_fetcher is None:
        json_fetcher = default_json_fetcher

    existing = json.loads(target.read_text(encoding="utf-8"))
    current_version = existing.get("version")
    if not current_version:
        raise ValueError("Current manifest lacks a version string")

    release = json_fetcher(LATEST_RELEASE_API)
    manifest = create_manifest(release)
    latest_version = manifest["version"]
    is_newer = check_version_order(current_version, latest_version)
    return UpdateStatus(
        update_available=is_newer,
        current_version=current_version,
        latest_version=latest_version,
    )


def run_update(
    manifest_path: str | Path,
    tag: str | None = None,
    json_fetcher=None,
    downloader=None,
) -> bool:
    """Validate release metadata, verify archives, and atomically update the manifest."""
    target = Path(manifest_path)
    _check_manifest_path(target)
    if json_fetcher is None:
        json_fetcher = default_json_fetcher

    if tag is not None:
        parse_tag(tag)
        release_url = f"{RELEASES_API}/tags/{tag}"
    else:
        release_url = LATEST_RELEASE_API

    release = json_fetcher(release_url)
    candidate_manifest = create_manifest(release)

    if target.exists():
        existing = json.loads(target.read_text(encoding="utf-8"))
        old_version = existing.get("version")
        if old_version:
            check_version_order(old_version, candidate_manifest["version"])
        candidate_text = json.dumps(
            create_manifest(release, bin_entries=existing.get("bin")), indent=4
        ) + "\n"
        if target.read_text(encoding="utf-8") == candidate_text:
            return False

    verified_bin = verify_archives(candidate_manifest, downloader=downloader)
    final_manifest = create_manifest(release, bin_entries=verified_bin)
    new_text = json.dumps(final_manifest, indent=4) + "\n"
    if target.exists() and target.read_text(encoding="utf-8") == new_text:
        return False

    _atomic_write_text(target, new_text)
    return True


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Update llama-cpp-prism-cuda Scoop manifest from PrismML GitHub releases"
    )
    parser.add_argument(
        "--output",
        default=os.path.join("bucket", TARGET_MANIFEST_NAME),
        help=f"Path to manifest file (default: bucket/{TARGET_MANIFEST_NAME})",
    )
    parser.add_argument(
        "--tag",
        help="Generate manifest for a specific PrismML tag (e.g. prism-b12232-f702476)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Check whether an update is available without writing the manifest",
    )
    args = parser.parse_args()

    target = Path(args.output)
    if args.check:
        if not target.is_file():
            print(f"Error: Manifest file not found: {target}", file=sys.stderr)
            sys.exit(1)
        status = check_update_available(target)
        if status.update_available:
            print(f"Update available: {status.current_version} -> {status.latest_version}")
        else:
            print(f"Manifest is up to date at version {status.current_version}")
        return

    updated = run_update(target, tag=args.tag)
    if updated:
        written = json.loads(target.read_text(encoding="utf-8"))
        print(f"Updated {target} to {written['version']}")
    else:
        print("Manifest already current")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError, zipfile.BadZipFile) as exc:
        print(f"Update failed: {exc}", file=sys.stderr)
        sys.exit(1)
