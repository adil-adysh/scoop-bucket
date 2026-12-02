#!/usr/bin/env python3
"""Generate and update the Scoop manifest for Strata Control CLI (Windows x64)."""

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

OWNER = "Niko1221"
REPO = "Strata"
RELEASES_API = f"https://api.github.com/repos/{OWNER}/{REPO}/releases"
LATEST_RELEASE_API = f"{RELEASES_API}/latest"
ASSET_HOST = f"https://github.com/{OWNER}/{REPO}/releases/download/"

PLATFORM = "windows-x86_64"
TARGET_MANIFEST_NAME = "strata.json"

TAG_PATTERN = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$", flags=re.ASCII)
VERSION_PATTERN = re.compile(r"^(\d+)\.(\d+)\.(\d+)$", flags=re.ASCII)
CONTROL_VERSION_PATTERN = re.compile(r"^(\d+(?:\.\d+){1,3})$", flags=re.ASCII)
CONTROL_ASSET_PATTERN = re.compile(
    r"^strata-control-(\d+(?:\.\d+){1,3})-windows-x86_64\.zip$",
    flags=re.ASCII,
)
SHA_PATTERN = re.compile(r"^sha256:([a-fA-F0-9]{64})$", flags=re.ASCII)
HEX64_PATTERN = re.compile(r"^[a-fA-F0-9]{64}$", flags=re.ASCII)

REQUIRED_ZIP_ENTRIES = (
    "bin/strata.cmd",
    "bin/strata-direct.ps1",
    "strata.py",
    "VERSION",
    "BUNDLE.json",
    "python/python.exe",
    "strata_cli/cli.py",
    "strata_cli/handover.py",
    "strata_cli/update_cmd.py",
    "strata_control/engine_component.py",
)

PRE_INSTALL_SCRIPT = [
    "$wrapper = @'",
    "@echo off",
    "setlocal",
    "set \"STRATA_NO_HANDOVER=1\"",
    "if /i \"%~1\"==\"update\" goto :check_update_args",
    "if /i \"%~1\"==\"components\" if /i \"%~2\"==\"update\" goto :check_update_args",
    "call \"%~dp0strata.cmd\" %*",
    "exit /b %errorlevel%",
    ":check_update_args",
    "set \"_skip_nocontrol=\"",
    "call :scan_args %*",
    "if defined _skip_nocontrol (",
    "    call \"%~dp0strata.cmd\" %*",
    "    exit /b %errorlevel%",
    ")",
    "call \"%~dp0strata.cmd\" %* --no-control",
    "exit /b %errorlevel%",
    ":scan_args",
    "if \"%~1\"==\"\" exit /b 0",
    "if \"%~1\"==\"-h\" set \"_skip_nocontrol=1\"",
    "if \"%~1\"==\"--help\" set \"_skip_nocontrol=1\"",
    "if \"%~1\"==\"--no-control\" set \"_skip_nocontrol=1\"",
    "shift",
    "goto :scan_args",
    "'@",
    "$targetPath = Join-Path $dir 'bin\\strata-scoop.cmd'",
    "if (-not (Test-Path -LiteralPath (Join-Path $dir 'bin\\strata.cmd') -PathType Leaf)) {",
    "    throw 'Missing upstream bin\\strata.cmd in extracted Strata Control archive'",
    "}",
    "Set-Content -LiteralPath $targetPath -Value $wrapper -Encoding Ascii",
]

UpdateStatus = namedtuple(
    "UpdateStatus", ["update_available", "current_version", "latest_version"]
)


def parse_tag(tag: str) -> tuple[str, tuple[int, int, int]]:
    """Parse a Strata release tag like v0.2.24."""
    if not isinstance(tag, str):
        raise ValueError(f"Invalid release tag type: {type(tag).__name__}")
    match = TAG_PATTERN.fullmatch(tag)
    if not match:
        raise ValueError(
            f"Release tag '{tag}' does not match expected format 'vX.Y.Z'"
        )
    version = f"{match.group(1)}.{match.group(2)}.{match.group(3)}"
    return version, (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def parse_version(version: str) -> tuple[int, int, int]:
    """Parse a Strata manifest version string like 0.2.24."""
    if not isinstance(version, str):
        raise ValueError(f"Invalid version type: {type(version).__name__}")
    match = VERSION_PATTERN.fullmatch(version)
    if not match:
        raise ValueError(
            f"Version '{version}' does not match expected format 'X.Y.Z'"
        )
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def check_version_order(current_version: str, new_version: str) -> bool:
    """Reject semver downgrades and return True if new_version differs/advances."""
    cur_tuple = parse_version(current_version)
    new_tuple = parse_version(new_version)
    if new_tuple < cur_tuple:
        raise ValueError(
            f"Release version {new_version} is a downgrade from current version {current_version}"
        )
    return new_tuple != cur_tuple


def default_json_fetcher(url: str, timeout: int = 30) -> dict:
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "scoop-bucket-strata-updater/1.0",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.load(response)


def default_text_fetcher(url: str, timeout: int = 30) -> str:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "scoop-bucket-strata-updater/1.0"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return response.read().decode("utf-8")


def default_stream_downloader(url: str, dest_file, timeout: int = 120) -> str:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "scoop-bucket-strata-updater/1.0"},
    )
    digest = hashlib.sha256()
    with urllib.request.urlopen(req, timeout=timeout) as response:
        while chunk := response.read(1024 * 1024):
            digest.update(chunk)
            dest_file.write(chunk)
    return digest.hexdigest().lower()


def parse_install_manifest(text: str) -> dict[str, tuple[str, str, str, int]]:
    """Parse Strata's install-manifest.txt into {platform: (control_ver, filename, sha256, size)}."""
    entries: dict[str, tuple[str, str, str, int]] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) != 5:
            raise ValueError(f"Malformed install-manifest.txt line: {raw_line!r}")
        plat, ctrl_ver, filename, sha, size_str = parts
        if not CONTROL_VERSION_PATTERN.fullmatch(ctrl_ver):
            raise ValueError(f"Invalid control version in install-manifest.txt: {ctrl_ver!r}")
        if not HEX64_PATTERN.fullmatch(sha):
            raise ValueError(f"Invalid SHA256 in install-manifest.txt: {sha!r}")
        try:
            size = int(size_str)
        except ValueError as exc:
            raise ValueError(f"Invalid size in install-manifest.txt: {size_str!r}") from exc
        if size <= 0:
            raise ValueError(f"Non-positive size in install-manifest.txt: {size}")
        entries[plat] = (ctrl_ver, filename, sha.lower(), size)
    return entries


def parse_sha256sums(text: str) -> dict[str, str]:
    """Parse Strata's SHA256SUMS.txt into {filename: sha256}."""
    sums: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            raise ValueError(f"Malformed SHA256SUMS.txt line: {raw_line!r}")
        sha, filename = parts[0], parts[1].strip()
        if filename.startswith("*"):
            filename = filename[1:]
        if not HEX64_PATTERN.fullmatch(sha):
            raise ValueError(f"Invalid SHA256 in SHA256SUMS.txt: {sha!r}")
        sums[filename] = sha.lower()
    return sums


def create_manifest(release: dict, text_fetcher=None) -> dict:
    """Construct and validate a Scoop manifest from a Strata GitHub release payload."""
    if release.get("draft") is True or release.get("prerelease") is True:
        raise ValueError("Latest release is not a stable release")

    if text_fetcher is None:
        text_fetcher = default_text_fetcher

    tag = release.get("tag_name", "")
    version, _ = parse_tag(tag)

    assets = {asset.get("name"): asset for asset in release.get("assets", [])}
    control_assets = [
        name for name in assets if name and CONTROL_ASSET_PATTERN.fullmatch(name)
    ]
    if len(control_assets) != 1:
        raise ValueError(
            f"Expected exactly one Windows x86_64 Control asset, found: {sorted(control_assets)}"
        )

    filename = control_assets[0]
    control_version = CONTROL_ASSET_PATTERN.fullmatch(filename).group(1)
    control_asset = assets[filename]
    download_url = control_asset.get("browser_download_url", "")
    expected_url = ASSET_HOST + tag + "/" + filename
    if download_url != expected_url:
        raise ValueError(f"Unexpected release URL for {filename}: {download_url}")

    digest_match = SHA_PATTERN.fullmatch(control_asset.get("digest") or "")
    if not digest_match:
        raise ValueError(f"Missing SHA256 release asset digest for {filename}")
    asset_sha = digest_match.group(1).lower()

    for required_meta in ("install-manifest.txt", "SHA256SUMS.txt", "strata-feed.json", "strata-feed.json.sig"):
        if required_meta not in assets:
            raise ValueError(f"Missing release asset: {required_meta}")
        meta_url = assets[required_meta].get("browser_download_url", "")
        if meta_url != ASSET_HOST + tag + "/" + required_meta:
            raise ValueError(f"Unexpected release URL for {required_meta}: {meta_url}")

    manifest_txt = text_fetcher(assets["install-manifest.txt"]["browser_download_url"])
    manifest_entries = parse_install_manifest(manifest_txt)
    if PLATFORM not in manifest_entries:
        raise ValueError(f"Platform '{PLATFORM}' missing from install-manifest.txt")
    m_ctrl, m_file, m_sha, m_size = manifest_entries[PLATFORM]
    if m_ctrl != control_version or m_file != filename or m_sha != asset_sha:
        raise ValueError(
            f"install-manifest.txt mismatch for {PLATFORM}: "
            f"got ({m_ctrl}, {m_file}, {m_sha}), expected ({control_version}, {filename}, {asset_sha})"
        )
    asset_size = control_asset.get("size")
    if isinstance(asset_size, int) and asset_size != m_size:
        raise ValueError(
            f"Asset size mismatch for {filename}: release asset {asset_size} != install-manifest.txt {m_size}"
        )

    sums_txt = text_fetcher(assets["SHA256SUMS.txt"]["browser_download_url"])
    sums = parse_sha256sums(sums_txt)
    if filename not in sums:
        raise ValueError(f"{filename} missing from SHA256SUMS.txt")
    if sums[filename] != asset_sha:
        raise ValueError(
            f"SHA256SUMS.txt mismatch for {filename}: {sums[filename]} != {asset_sha}"
        )

    return {
        "version": version,
        "description": "Strata local AI control CLI with signed GPU engine and model management",
        "homepage": f"https://github.com/{OWNER}/{REPO}",
        "license": "MIT",
        "architecture": {
            "64bit": {
                "url": download_url,
                "hash": asset_sha,
            }
        },
        "pre_install": PRE_INSTALL_SCRIPT,
        "bin": [
            [
                "bin\\strata-scoop.cmd",
                "strata",
            ]
        ],
        "checkver": {
            "url": LATEST_RELEASE_API,
            "jsonpath": "$.assets[?(@.name =~ /^strata-control-[0-9]+\\.[0-9]+\\.[0-9]+(?:-.+)?-windows-x86_64\\.zip$/)].browser_download_url",
            "regex": "download/v(?<version>[0-9]+\\.[0-9]+\\.[0-9]+)/strata-control-(?<control>[0-9]+(?:\\.[0-9]+){1,3})-windows-x86_64\\.zip",
        },
        "autoupdate": {
            "architecture": {
                "64bit": {
                    "url": f"{ASSET_HOST}v$version/strata-control-$matchControl-{PLATFORM}.zip",
                    "hash": {
                        "url": f"{ASSET_HOST}v$version/SHA256SUMS.txt"
                    },
                }
            }
        },
        "notes": [
            "Scoop manages the Strata Control CLI lifecycle; Control self-handover and Control updates in `strata update` are disabled under Scoop.",
            "Run `strata update --check` or `strata update` to inspect or install signed hardware-specific inference engines into %LOCALAPPDATA%\\Strata\\components.",
            "Models, run configs, and user settings remain persistent in %LOCALAPPDATA%\\Strata and %APPDATA%\\Strata across Scoop upgrades, resets, and uninstalls.",
        ],
    }


def _validate_zip_paths(names: list[str], url: str) -> set[str]:
    entry_set: set[str] = set()
    for raw_name in names:
        if not raw_name:
            raise ValueError(f"Archive {url} contains empty member name")
        normalized = raw_name.replace("\\", "/")
        if normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized):
            raise ValueError(f"Archive {url} contains absolute path: {raw_name}")
        parts = [p for p in normalized.split("/") if p]
        if ".." in parts:
            raise ValueError(f"Archive {url} contains path traversal: {raw_name}")
        entry_set.add(normalized.rstrip("/"))
    return entry_set


def verify_archive(manifest: dict, downloader=None) -> str:
    """Download, SHA-256 verify, and validate Strata Control archive layout and update protocol."""
    if downloader is None:
        downloader = default_stream_downloader

    arch = manifest["architecture"]["64bit"]
    url = arch["url"]
    expected_hash = arch["hash"].lower()

    filename = url.rsplit("/", 1)[-1]
    match = CONTROL_ASSET_PATTERN.fullmatch(filename)
    if not match:
        raise ValueError(f"Unexpected Control archive filename: {filename}")
    expected_control_ver = match.group(1)

    with tempfile.TemporaryFile() as archive_file:
        actual_hash = downloader(url, archive_file)
        if actual_hash != expected_hash:
            raise ValueError(
                f"SHA256 mismatch for {url}: expected {expected_hash}, got {actual_hash}"
            )
        archive_file.seek(0)
        with zipfile.ZipFile(archive_file) as zf:
            entries = _validate_zip_paths(zf.namelist(), url)
            missing = set(REQUIRED_ZIP_ENTRIES).difference(entries)
            if missing:
                raise ValueError(
                    f"Missing required files in {filename}: {sorted(missing)}"
                )

            version_txt = zf.read("VERSION").decode("utf-8-sig").strip()
            if version_txt != expected_control_ver:
                raise ValueError(
                    f"VERSION inside archive ({version_txt}) != expected control version ({expected_control_ver})"
                )

            bundle = json.loads(zf.read("BUNDLE.json").decode("utf-8-sig"))
            if bundle.get("component") != "strata-control":
                raise ValueError(
                    f"Unexpected BUNDLE.json component: {bundle.get('component')!r}"
                )
            if bundle.get("version") != expected_control_ver:
                raise ValueError(
                    f"BUNDLE.json version ({bundle.get('version')}) != expected ({expected_control_ver})"
                )
            if bundle.get("target") != PLATFORM:
                raise ValueError(
                    f"Unexpected BUNDLE.json target: {bundle.get('target')!r}"
                )

            handover_py = zf.read("strata_cli/handover.py").decode("utf-8", errors="replace")
            if "STRATA_NO_HANDOVER" not in handover_py:
                raise ValueError(
                    "Upstream strata_cli/handover.py no longer references STRATA_NO_HANDOVER"
                )
            update_cmd_py = zf.read("strata_cli/update_cmd.py").decode("utf-8", errors="replace")
            if "--no-control" not in update_cmd_py:
                raise ValueError(
                    "Upstream strata_cli/update_cmd.py no longer supports --no-control"
                )

    print(f"Verified SHA256, layout, and Control protocol: {filename}")
    return expected_control_ver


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
    manifest_path: str | Path, json_fetcher=None, text_fetcher=None
) -> UpdateStatus:
    """Check whether a newer valid Strata release is available without modifying disk."""
    target = Path(manifest_path)
    _check_manifest_path(target)
    if json_fetcher is None:
        json_fetcher = default_json_fetcher
    if text_fetcher is None:
        text_fetcher = default_text_fetcher

    existing = json.loads(target.read_text(encoding="utf-8"))
    current_version = existing.get("version")
    if not current_version:
        raise ValueError("Current manifest lacks a version string")

    release = json_fetcher(LATEST_RELEASE_API)
    manifest = create_manifest(release, text_fetcher=text_fetcher)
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
    text_fetcher=None,
    downloader=None,
) -> bool:
    """Validate release metadata, verify archive, and atomically update the manifest."""
    target = Path(manifest_path)
    _check_manifest_path(target)
    if json_fetcher is None:
        json_fetcher = default_json_fetcher
    if text_fetcher is None:
        text_fetcher = default_text_fetcher

    if tag is not None:
        parse_tag(tag)
        release_url = f"{RELEASES_API}/tags/{tag}"
    else:
        release_url = LATEST_RELEASE_API

    release = json_fetcher(release_url)
    candidate_manifest = create_manifest(release, text_fetcher=text_fetcher)

    if target.exists():
        existing = json.loads(target.read_text(encoding="utf-8"))
        old_version = existing.get("version")
        if old_version:
            check_version_order(old_version, candidate_manifest["version"])
        candidate_text = json.dumps(candidate_manifest, indent=4) + "\n"
        if target.read_text(encoding="utf-8") == candidate_text:
            return False

    verify_archive(candidate_manifest, downloader=downloader)
    new_text = json.dumps(candidate_manifest, indent=4) + "\n"
    if target.exists() and target.read_text(encoding="utf-8") == new_text:
        return False

    _atomic_write_text(target, new_text)
    return True


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Update strata Scoop manifest from Niko1221/Strata GitHub releases"
    )
    parser.add_argument(
        "--output",
        default=os.path.join("bucket", TARGET_MANIFEST_NAME),
        help=f"Path to manifest file (default: bucket/{TARGET_MANIFEST_NAME})",
    )
    parser.add_argument(
        "--tag",
        help="Generate manifest for a specific Strata tag (e.g. v0.2.24)",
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
