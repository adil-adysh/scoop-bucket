#!/usr/bin/env python3
"""Provision and SHA-256 verify NVIDIA CUDA Toolkit redistributables on Windows."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import urllib.request
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from toolchain_config import load_toolchain_config

REDIST_BASE_URL = "https://developer.download.nvidia.com/compute/cuda/redist"


def fetch_redistrib_manifest(manifest_url: str, timeout: int = 30) -> dict:
    req = urllib.request.Request(manifest_url, headers={"User-Agent": "scoop-bucket-cuda-provision/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


def compute_redist_plan(manifest: dict, components: list[str], arch: str = "windows-x86_64") -> dict:
    """Resolve exact URLs, SHA-256 digests, versions, and composite cache key for CUDA components."""
    items: list[dict[str, str]] = []
    digest = hashlib.sha256()
    for name in components:
        pkg = manifest.get(name)
        if not isinstance(pkg, dict):
            raise ValueError(f"CUDA redistrib manifest missing component: {name}")
        entry = pkg.get(arch)
        if not isinstance(entry, dict):
            raise ValueError(f"CUDA redistrib component '{name}' missing platform '{arch}'")
        rel_path = entry.get("relative_path")
        sha256 = (entry.get("sha256") or "").lower()
        version = str(pkg.get("version") or entry.get("version") or "unknown")
        if not rel_path or len(sha256) != 64:
            raise ValueError(f"Incomplete redistrib metadata for '{name}': {entry}")
        items.append(
            {
                "component": name,
                "version": version,
                "relative_path": rel_path,
                "url": f"{REDIST_BASE_URL}/{rel_path}",
                "sha256": sha256,
            }
        )
        digest.update(f"{name}:{version}:{sha256}\n".encode("utf-8"))
    return {
        "components": items,
        "components_hash": digest.hexdigest()[:16],
    }


def _download_verified(url: str, expected_sha256: str, dest: Path, timeout: int = 300) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": "scoop-bucket-cuda-provision/1.0"})
    hasher = hashlib.sha256()
    with urllib.request.urlopen(req, timeout=timeout) as resp, dest.open("wb") as fh:
        while chunk := resp.read(1024 * 1024):
            hasher.update(chunk)
            fh.write(chunk)
    actual = hasher.hexdigest().lower()
    if actual != expected_sha256.lower():
        raise ValueError(f"SHA256 mismatch for {url}: expected {expected_sha256}, got {actual}")


def _safe_extract_component_zip(zip_path: Path, cuda_root: Path) -> None:
    """Extract NVIDIA redist archive stripping top-level <component>-archive/ prefix safely."""
    root_resolved = cuda_root.resolve()
    with zipfile.ZipFile(zip_path) as zf:
        for member in zf.infolist():
            if member.is_dir():
                continue
            parts = Path(member.filename).parts
            if len(parts) < 2:
                continue
            rel = Path(*parts[1:])
            if rel.is_absolute() or ".." in rel.parts:
                raise ValueError(f"Unsafe zip entry path: {member.filename}")
            target = (root_resolved / rel).resolve()
            if not str(target).startswith(str(root_resolved)):
                raise ValueError(f"Zip slip path rejected: {member.filename}")
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(member) as src, target.open("wb") as dst:
                shutil.copyfileobj(src, dst)


def provision_cuda_toolkit(
    cuda_root: Path,
    toolkit_version: str | None = None,
    manifest_url: str | None = None,
    components: list[str] | None = None,
    dry_run: bool = False,
) -> dict:
    tc = load_toolchain_config()
    cu = tc["cuda"]
    ver = toolkit_version or cu["toolkit_version"]
    url = manifest_url or (
        f"{REDIST_BASE_URL}/redistrib_{ver}.json" if toolkit_version else cu["redistrib_manifest_url"]
    )
    comps = components or cu["components"]

    manifest = fetch_redistrib_manifest(url)
    plan = compute_redist_plan(manifest, comps)
    plan["toolkit_version"] = ver
    plan["redistrib_manifest_url"] = url

    if dry_run:
        return plan

    cuda_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="cuda-redist-") as tmp_dir:
        tmp = Path(tmp_dir)
        for item in plan["components"]:
            archive_path = tmp / Path(item["relative_path"]).name
            print(f"Downloading & verifying {item['component']} ({item['version']})...", flush=True)
            _download_verified(item["url"], item["sha256"], archive_path)
            _safe_extract_component_zip(archive_path, cuda_root)

    provenance_file = cuda_root / "CUDA-PROVENANCE.json"
    provenance_file.write_text(json.dumps(plan, indent=2) + "\n", encoding="utf-8")
    return plan


def main() -> None:
    parser = argparse.ArgumentParser(description="Provision verified CUDA Toolkit redistributables")
    parser.add_argument("--cuda-root", required=True, help="Target CUDA installation directory")
    parser.add_argument("--toolkit-version", default=None, help="Override CUDA toolkit version (e.g. 13.5.0)")
    parser.add_argument("--plan-only", action="store_true", help="Compute component plan and cache hash only")
    parser.add_argument("--github-output", default=None, help="Optional GITHUB_OUTPUT file to write key/hash")
    args = parser.parse_args()

    plan = provision_cuda_toolkit(
        Path(args.cuda_root),
        toolkit_version=args.toolkit_version,
        dry_run=args.plan_only,
    )
    if args.github_output:
        tc = load_toolchain_config()
        schema = tc["cache"]["schema_version"]
        out_path = Path(args.github_output)
        with out_path.open("a", encoding="utf-8") as fh:
            fh.write(f"toolkit_version={plan['toolkit_version']}\n")
            fh.write(f"components_hash={plan['components_hash']}\n")
            fh.write(
                f"cache_key=cuda-toolkit-win-x64-{plan['toolkit_version']}-{plan['components_hash']}-{schema}\n"
            )
    print(json.dumps({"toolkit_version": plan["toolkit_version"], "components_hash": plan["components_hash"]}, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        print(f"CUDA provisioning error: {exc}", file=sys.stderr)
        sys.exit(1)
