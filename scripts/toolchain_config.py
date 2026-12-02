#!/usr/bin/env python3
"""Centralized loader and configuration resolver for CUDA 13 builds and caching."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

DEFAULT_TOOLCHAIN_CONFIG = Path(__file__).resolve().parent.parent / "config" / "cuda-toolchain.json"
DEFAULT_PACKAGES_CONFIG = Path(__file__).resolve().parent.parent / "config" / "packages.json"


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def load_toolchain_config(path: str | Path = DEFAULT_TOOLCHAIN_CONFIG) -> dict[str, Any]:
    """Load and validate config/cuda-toolchain.json."""
    cfg_path = Path(path)
    data = json.loads(cfg_path.read_text(encoding="utf-8"))
    for section in ("upstream_reference", "cuda", "toolchain", "dependencies", "cache", "actions"):
        if section not in data or not isinstance(data[section], dict):
            raise ValueError(f"Toolchain config missing object section: {section}")
    cuda = data["cuda"]
    for key in ("major_version", "toolkit_version", "redistrib_manifest_url", "components", "runtime_dlls", "architectures"):
        if not cuda.get(key):
            raise ValueError(f"Toolchain cuda config missing required field: {key}")
    return data


def load_packages_config(path: str | Path = DEFAULT_PACKAGES_CONFIG) -> dict[str, Any]:
    """Load and validate config/packages.json."""
    cfg_path = Path(path)
    data = json.loads(cfg_path.read_text(encoding="utf-8"))
    packages = data.get("packages")
    if not isinstance(packages, dict) or not packages:
        raise ValueError("Packages config must define a non-empty 'packages' mapping")
    return packages


def resolve_package_plan(
    package_id: str,
    toolchain_cfg: dict[str, Any] | None = None,
    packages_cfg: dict[str, Any] | None = None,
    toolkit_override: str | None = None,
) -> dict[str, Any]:
    """Resolve effective toolchain, CMake options, cache keys, and deterministic config_hash."""
    tc = toolchain_cfg if toolchain_cfg is not None else load_toolchain_config()
    pkgs = packages_cfg if packages_cfg is not None else load_packages_config()
    if package_id not in pkgs:
        raise KeyError(f"Unknown managed package: {package_id}")

    pkg = pkgs[package_id]
    cuda_cfg = dict(tc["cuda"])
    if toolkit_override:
        major = toolkit_override.split(".")[0]
        cuda_cfg["major_version"] = major
        cuda_cfg["toolkit_version"] = toolkit_override
        cuda_cfg["redistrib_manifest_url"] = (
            f"https://developer.download.nvidia.com/compute/cuda/redist/redistrib_{toolkit_override}.json"
        )

    effective_archs = pkg.get("cuda_architectures") or cuda_cfg["architectures"]
    cmake_options = list(pkg.get("cmake_options") or [])
    cmake_options.append(f"-DCMAKE_CUDA_ARCHITECTURES={effective_archs}")

    config_identity = {
        "schema_version": tc.get("schema_version"),
        "infra_revision": tc.get("infra_revision"),
        "package_id": package_id,
        "upstream_repo": pkg["upstream_repo"],
        "source_subdir": pkg.get("source_subdir", "."),
        "cuda_major": cuda_cfg["major_version"],
        "cuda_toolkit": cuda_cfg["toolkit_version"],
        "cuda_components": cuda_cfg["components"],
        "runtime_dlls": cuda_cfg["runtime_dlls"],
        "cuda_architectures": effective_archs,
        "compiler_family": tc["toolchain"]["compiler_family"],
        "generator": tc["toolchain"]["generator"],
        "build_type": tc["toolchain"]["build_type"],
        "cmake_options": cmake_options,
        "build_targets": pkg.get("build_targets") or [],
        "boringssl": tc["dependencies"]["boringssl"] if pkg.get("use_boringssl_source_cache") else None,
        "archive_prefix": pkg["archive_prefix"],
        "cudart_archive_name": pkg["cudart_archive_name"],
        "features": pkg.get("features", {}),
    }
    config_hash = hashlib.sha256(_canonical_json(config_identity).encode("utf-8")).hexdigest()

    ccache_cfg = dict(pkg.get("ccache") or {})
    ccache_key = (
        f"{ccache_cfg.get('key_prefix', package_id)}"
        f"-{cuda_cfg['toolkit_version']}"
        f"-{tc['toolchain']['compiler_family']}"
        f"-{tc['cache']['schema_version']}"
    )

    return {
        "package_id": package_id,
        "package": pkg,
        "cuda": cuda_cfg,
        "toolchain": tc["toolchain"],
        "dependencies": tc["dependencies"],
        "cache": tc["cache"],
        "effective_cuda_architectures": effective_archs,
        "cmake_options": cmake_options,
        "ccache_key": ccache_key,
        "config_identity": config_identity,
        "config_hash": config_hash,
    }


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Inspect resolved CUDA package build configuration")
    parser.add_argument("package_id", help="Package id from config/packages.json")
    parser.add_argument("--toolkit-override", default=None, help="Optional CUDA toolkit version override (e.g. 13.5.0)")
    args = parser.parse_args()
    print(json.dumps(resolve_package_plan(args.package_id, toolkit_override=args.toolkit_override), indent=2))
