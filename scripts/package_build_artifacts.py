#!/usr/bin/env python3
"""Package, validate PE imports, and emit provenance for built Windows CUDA binaries."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import sys
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_orchestrator import build_provenance, render_step_summary
from toolchain_config import resolve_package_plan

FORBIDDEN_EXTERNAL_DLLS = ("libssl-3-x64.dll", "libcrypto-3-x64.dll")
CUDA_RUNTIME_PREFIXES = ("cudart64_", "cublas64_", "cublaslt64_")


def find_built_binaries(build_dir: Path, required_exes: list[str]) -> Path:
    """Locate the directory inside build_dir holding built executables."""
    candidates = [
        build_dir / "bin" / "Release",
        build_dir / "bin",
        build_dir / "Release",
        build_dir,
    ]
    for cand in candidates:
        if cand.is_dir() and all((cand / exe).is_file() for exe in required_exes):
            return cand
    raise FileNotFoundError(
        f"Could not find required executables {required_exes} under {build_dir}"
    )


def find_cuda_runtime_dlls(cuda_path: Path, runtime_dlls: list[str]) -> dict[str, Path]:
    """Locate required CUDA runtime DLLs under CUDA_PATH."""
    search_dirs = [cuda_path / "bin" / "x64", cuda_path / "bin", cuda_path / "lib" / "x64"]
    found: dict[str, Path] = {}
    for dll in runtime_dlls:
        for d in search_dirs:
            cand = d / dll
            if cand.is_file():
                found[dll] = cand
                break
        if dll not in found:
            raise FileNotFoundError(f"CUDA runtime DLL '{dll}' not found under {cuda_path}")
    return found


def check_forbidden_pe_imports(binary_path: Path, forbidden: tuple[str, ...] = FORBIDDEN_EXTERNAL_DLLS) -> list[str]:
    """Scan binary image ASCII strings for unwanted external DLL dependencies."""
    data = binary_path.read_bytes()
    imports = {
        m.decode("ascii", "ignore").rstrip("\x00").lower()
        for m in re.findall(rb"[A-Za-z0-9_.\-]+\.dll\x00", data, flags=re.IGNORECASE)
    }
    return sorted(f for f in forbidden if f.lower() in imports)


def create_flat_zip(source_dir: Path, zip_path: Path) -> None:
    """Create a deterministic flat zip archive containing root-level files only."""
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for item in sorted(source_dir.iterdir(), key=lambda p: p.name):
            if item.is_file():
                zf.write(item, arcname=item.name)


def package_build(
    package_id: str,
    build_dir: Path,
    source_dir: Path,
    cuda_path: Path,
    dist_dir: Path,
    upstream_commit: str,
    build_number: int,
    version: str,
    tag: str,
    rebuild_number: int,
    compiler_version: str,
    infra_commit: str,
    ccache_stats: dict | None = None,
    provenance_file: Path | None = None,
    decision_reason: str = "manual",
    build_duration_s: str = "n/a",
    publish_status: str = "staged",
    toolkit_override: str | None = None,
    summary_file: Path | None = None,
) -> dict:
    """Stage binary and CUDA runtime archives, verify invariants, and write provenance."""
    plan = resolve_package_plan(package_id, toolkit_override=toolkit_override)
    pkg = plan["package"]
    cuda_cfg = plan["cuda"]

    bin_src = find_built_binaries(build_dir, pkg["required_core_exes"])
    cudart_files = find_cuda_runtime_dlls(cuda_path, cuda_cfg["runtime_dlls"])

    stage_root = dist_dir.parent / f"_stage_{package_id}"
    stage_bin = stage_root / "bin"
    stage_cudart = stage_root / "cudart"
    shutil.rmtree(stage_root, ignore_errors=True)
    stage_bin.mkdir(parents=True, exist_ok=True)
    stage_cudart.mkdir(parents=True, exist_ok=True)
    dist_dir.mkdir(parents=True, exist_ok=True)

    # Stage executables + non-CUDA runtime DLLs
    for exe in sorted(bin_src.glob("*.exe")):
        shutil.copy2(exe, stage_bin / exe.name)
    for dll in sorted(bin_src.glob("*.dll")):
        if dll.name.lower().startswith(CUDA_RUNTIME_PREFIXES):
            continue
        shutil.copy2(dll, stage_bin / dll.name)

    missing_dlls = [d for d in (pkg.get("required_bin_dlls") or []) if not (stage_bin / d).is_file()]
    if missing_dlls:
        raise FileNotFoundError(
            f"Missing required non-CUDA runtime DLL(s) {missing_dlls} in {bin_src}"
        )

    for doc_name in ("LICENSE", "README.md"):
        doc_path = source_dir / doc_name
        if doc_path.is_file():
            shutil.copy2(doc_path, stage_bin / doc_name)

    # Check PE imports for forbidden OpenSSL dynamic DLLs
    for file_path in sorted(stage_bin.iterdir()):
        if file_path.suffix.lower() in (".exe", ".dll"):
            bad = check_forbidden_pe_imports(file_path)
            if bad:
                raise ValueError(f"{file_path.name} links forbidden external DLL(s): {bad}")

    for dll_name, dll_path in cudart_files.items():
        shutil.copy2(dll_path, stage_cudart / dll_name)

    rt_comp = {}
    if provenance_file and provenance_file.is_file():
        rt_comp = json.loads(provenance_file.read_text(encoding="utf-8"))

    # Write preliminary BUILD-INFO.json inside binary zip
    pre_info = build_provenance(
        package_id=package_id,
        upstream_commit=upstream_commit,
        build_number=build_number,
        version=version,
        tag=tag,
        rebuild_number=rebuild_number,
        compiler_version=compiler_version,
        infra_commit=infra_commit,
        artifact_paths=[],
        ccache_stats=ccache_stats,
        runtime_components=rt_comp,
        toolkit_override=toolkit_override,
    )
    (stage_bin / "BUILD-INFO.json").write_text(json.dumps(pre_info, indent=2) + "\n", encoding="utf-8")

    bin_zip = dist_dir / f"{pkg['archive_prefix']}-{version}-bin-win-cuda-{cuda_cfg['major_version']}-x64.zip"
    cudart_zip = dist_dir / pkg["cudart_archive_name"]
    create_flat_zip(stage_bin, bin_zip)
    create_flat_zip(stage_cudart, cudart_zip)

    # Verify disjoint flat zip layout
    with zipfile.ZipFile(bin_zip) as bz, zipfile.ZipFile(cudart_zip) as cz:
        b_names = set(bz.namelist())
        c_names = set(cz.namelist())
        overlap = b_names.intersection(c_names)
        if overlap:
            raise ValueError(f"Overlapping files across archives: {sorted(overlap)}")

    final_info = build_provenance(
        package_id=package_id,
        upstream_commit=upstream_commit,
        build_number=build_number,
        version=version,
        tag=tag,
        rebuild_number=rebuild_number,
        compiler_version=compiler_version,
        infra_commit=infra_commit,
        artifact_paths=[bin_zip, cudart_zip],
        ccache_stats=ccache_stats,
        runtime_components=rt_comp,
        toolkit_override=toolkit_override,
    )
    (dist_dir / "BUILD-INFO.json").write_text(json.dumps(final_info, indent=2) + "\n", encoding="utf-8")
    sums = [f"{final_info['artifacts'][z.name]['sha256']}  {z.name}" for z in (bin_zip, cudart_zip)]
    (dist_dir / "SHA256SUMS.txt").write_text("\n".join(sums) + "\n", encoding="utf-8")

    if summary_file:
        md = render_step_summary(
            dict(
                final_info,
                decision_reason=decision_reason,
                build_duration_s=build_duration_s,
                validation_status="staged_and_pe_checked",
                publish_status=publish_status,
            )
        )
        with summary_file.open("a", encoding="utf-8") as fh:
            fh.write(md + "\n")

    shutil.rmtree(stage_root, ignore_errors=True)
    return {
        "bin_zip": bin_zip.name,
        "cudart_zip": cudart_zip.name,
        "config_hash": final_info["config_hash"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Package built CUDA artifacts and write provenance")
    parser.add_argument("--package-id", required=True)
    parser.add_argument("--build-dir", required=True)
    parser.add_argument("--source-dir", required=True)
    parser.add_argument("--cuda-path", required=True)
    parser.add_argument("--dist-dir", required=True)
    parser.add_argument("--upstream-commit", required=True)
    parser.add_argument("--build-number", type=int, required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--rebuild-number", type=int, default=0)
    parser.add_argument("--compiler-version", required=True)
    parser.add_argument("--infra-commit", required=True)
    parser.add_argument("--ccache-stats-json", default="{}")
    parser.add_argument("--decision-reason", default="manual")
    parser.add_argument("--build-duration-s", default="n/a")
    parser.add_argument("--publish-status", default="staged")
    parser.add_argument("--toolkit-override", default=None)
    parser.add_argument("--github-output", default=None)
    parser.add_argument("--summary-file", default=None)
    args = parser.parse_args()

    prov = Path(args.cuda_path) / "CUDA-PROVENANCE.json"
    res = package_build(
        package_id=args.package_id,
        build_dir=Path(args.build_dir),
        source_dir=Path(args.source_dir),
        cuda_path=Path(args.cuda_path),
        dist_dir=Path(args.dist_dir),
        upstream_commit=args.upstream_commit,
        build_number=args.build_number,
        version=args.version,
        tag=args.tag,
        rebuild_number=args.rebuild_number,
        compiler_version=args.compiler_version,
        infra_commit=args.infra_commit,
        ccache_stats=json.loads(args.ccache_stats_json),
        provenance_file=prov if prov.is_file() else None,
        decision_reason=args.decision_reason,
        build_duration_s=args.build_duration_s,
        publish_status=args.publish_status,
        toolkit_override=args.toolkit_override or None,
        summary_file=Path(args.summary_file) if args.summary_file else None,
    )
    if args.github_output:
        with Path(args.github_output).open("a", encoding="utf-8") as fh:
            for k, v in res.items():
                fh.write(f"{k}={v}\n")
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
