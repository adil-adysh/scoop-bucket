#!/usr/bin/env python3
"""Build eligibility decision engine, provenance writer, and CI observability reporter."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import urllib.request
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from toolchain_config import load_toolchain_config, load_packages_config, resolve_package_plan

REBUILD_SUFFIX_RE = re.compile(r"^b\d+-[0-9a-f]{7,}-r(\d+)$", flags=re.ASCII)


def default_json_fetcher(url: str, timeout: int = 30) -> Any:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "scoop-bucket-orchestrator/1.0",
    }
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


def parse_rebuild_number(version: str | None) -> int:
    if not version:
        return 0
    m = REBUILD_SUFFIX_RE.fullmatch(version)
    return int(m.group(1)) if m else 0


def format_version(build_number: int, short_sha: str, rebuild_number: int = 0) -> str:
    base = f"b{build_number}-{short_sha}"
    return f"{base}-r{rebuild_number}" if rebuild_number > 0 else base


def _find_latest_package_release(releases: list[dict], tag_prefix: str) -> dict | None:
    best: tuple[int, str, int, dict] | None = None
    pat = re.compile(rf"^{re.escape(tag_prefix)}b(\d+)-([0-9a-f]{{7,}})(?:-r(\d+))?$", flags=re.ASCII)
    for rel in releases:
        if not isinstance(rel, dict) or rel.get("draft") or rel.get("prerelease"):
            continue
        m = pat.fullmatch(rel.get("tag_name") or "")
        if not m:
            continue
        key = (int(m.group(1)), m.group(2), int(m.group(3) or 0), rel)
        if best is None or key[:3] > best[:3]:
            best = key
    return best[3] if best else None


def _max_existing_rebuild_for_commit(releases: list[dict], tag_prefix: str, short_commit: str) -> int | None:
    """Return the highest existing rebuild suffix for a given tag_prefix and short commit, or None."""
    pat = re.compile(
        rf"^{re.escape(tag_prefix)}b\d+-{re.escape(short_commit)}(?:-r(\d+))?$",
        flags=re.ASCII,
    )
    highest: int | None = None
    for rel in releases:
        if not isinstance(rel, dict):
            continue
        m = pat.fullmatch(rel.get("tag_name") or "")
        if m:
            num = int(m.group(1) or 0)
            if highest is None or num > highest:
                highest = num
    return highest


def _release_has_expected_assets(release: dict, archive_prefix: str, version: str, cudart_name: str, cuda_major: str) -> bool:
    names = {a.get("name") for a in release.get("assets", [])}
    bin_generic = f"{archive_prefix}-{version}-bin-win-cuda-{cuda_major}-x64.zip"
    bin_legacy = f"{archive_prefix}-{version}-bin-win-cuda-13.3-x64.zip"
    cudart_legacy = "cudart-llama-bin-win-cuda-13.3-x64.zip"
    has_bin = (bin_generic in names) or (bin_legacy in names)
    has_cudart = (cudart_name in names) or (cudart_legacy in names)
    return has_bin and has_cudart and ("BUILD-INFO.json" in names) and ("SHA256SUMS.txt" in names)


def evaluate_build_necessity(
    package_id: str,
    bucket_repo: str = "adil-adysh/scoop-bucket",
    upstream_ref: str | None = None,
    force_rebuild: bool = False,
    clean_build: bool = False,
    toolkit_override: str | None = None,
    json_fetcher=None,
) -> dict[str, Any]:
    """Decide whether a package needs a build and explain the exact reason."""
    fetcher = json_fetcher or default_json_fetcher
    tc = load_toolchain_config()
    pkgs = load_packages_config()
    plan = resolve_package_plan(package_id, tc, pkgs, toolkit_override=toolkit_override)
    pkg = plan["package"]

    target_ref = upstream_ref or pkg["revision_policy"]["branch"]
    commit_payload = fetcher(f"https://api.github.com/repos/{pkg['upstream_repo']}/commits/{target_ref}")
    upstream_commit = commit_payload["sha"]
    short_commit = upstream_commit[:7]

    releases = fetcher(f"https://api.github.com/repos/{bucket_repo}/releases?per_page=30")
    release_list = releases if isinstance(releases, list) else []
    latest_rel = _find_latest_package_release(release_list, pkg["tag_prefix"])
    max_existing_for_sha = _max_existing_rebuild_for_commit(release_list, pkg["tag_prefix"], short_commit)

    last_info: dict[str, Any] = {}
    last_version: str | None = None
    assets_complete = False
    if latest_rel:
        last_version = (latest_rel.get("tag_name") or "").removeprefix(pkg["tag_prefix"])
        assets_complete = _release_has_expected_assets(
            latest_rel, pkg["archive_prefix"], last_version, pkg["cudart_archive_name"], plan["cuda"]["major_version"]
        )
        for asset in latest_rel.get("assets", []):
            if asset.get("name") == "BUILD-INFO.json":
                last_info = fetcher(asset["browser_download_url"]) or {}
                break

    last_commit = last_info.get("upstream_commit")
    last_cfg_hash = last_info.get("config_hash")
    last_rebuild = int(last_info.get("rebuild_number", parse_rebuild_number(last_version)))

    should_build = False
    reason = "up_to_date"
    rebuild_number = 0

    def _next_rebuild() -> int:
        base = last_rebuild if (latest_rel and last_commit == upstream_commit) else -1
        if max_existing_for_sha is not None:
            base = max(base, max_existing_for_sha)
        return base + 1 if base >= 0 else 0

    if force_rebuild or clean_build:
        should_build = True
        reason = "manual_force_or_clean_rebuild"
        rebuild_number = _next_rebuild()
    elif pkg.get("publish_mode") == "validation_only":
        # Validation-only engine builds trigger when upstream branch commit advances or force_rebuild is set.
        if not latest_rel or last_commit != upstream_commit:
            should_build = True
            reason = "upstream_revision_changed_or_unbuilt"
    elif latest_rel is None:
        should_build = True
        reason = "no_existing_release"
    elif not assets_complete:
        should_build = True
        reason = "incomplete_release_assets"
        rebuild_number = _next_rebuild()
    elif last_commit != upstream_commit:
        should_build = True
        reason = "upstream_revision_changed"
        rebuild_number = _next_rebuild() if (last_commit is None and max_existing_for_sha is not None) else 0
    elif pkg.get("revision_policy", {}).get("mode") == "pinned":
        should_build = False
        reason = "pinned_up_to_date"
    elif last_cfg_hash != plan["config_hash"]:
        should_build = True
        reason = "toolchain_or_config_changed"
        rebuild_number = _next_rebuild()

    return {
        "package_id": package_id,
        "should_build": should_build,
        "reason": reason,
        "upstream_repo": pkg["upstream_repo"],
        "target_ref": target_ref,
        "upstream_commit": upstream_commit,
        "short_commit": short_commit,
        "rebuild_number": rebuild_number,
        "last_version": last_version,
        "last_upstream_commit": last_commit,
        "last_config_hash": last_cfg_hash,
        "config_hash": plan["config_hash"],
        "cuda_toolkit": plan["cuda"]["toolkit_version"],
        "cuda_major": plan["cuda"]["major_version"],
        "cuda_architectures": plan["effective_cuda_architectures"],
        "ccache_key": plan["ccache_key"],
    }


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest().lower()


def build_provenance(
    package_id: str,
    upstream_commit: str,
    build_number: int,
    version: str,
    tag: str,
    rebuild_number: int,
    compiler_version: str,
    infra_commit: str,
    artifact_paths: list[Path],
    ccache_stats: dict[str, Any] | None = None,
    runtime_components: dict[str, Any] | None = None,
    toolkit_override: str | None = None,
) -> dict[str, Any]:
    """Generate comprehensive BUILD-INFO.json provenance document."""
    tc = load_toolchain_config()
    plan = resolve_package_plan(package_id, tc, toolkit_override=toolkit_override)
    pkg = plan["package"]

    artifacts = {}
    for p in artifact_paths:
        if p.is_file():
            artifacts[p.name] = {
                "size_bytes": p.stat().st_size,
                "sha256": _file_sha256(p),
            }

    return {
        "schema_version": 2,
        "package_id": package_id,
        "version": version,
        "tag": tag,
        "rebuild_number": rebuild_number,
        "upstream_repo": pkg["upstream_repo"],
        "upstream_branch": pkg["revision_policy"].get("branch"),
        "upstream_commit": upstream_commit,
        "short_commit": upstream_commit[:7],
        "build_number": int(build_number),
        "infra_repo": os.environ.get("GITHUB_REPOSITORY", "adil-adysh/scoop-bucket"),
        "infra_commit": infra_commit,
        "infra_revision": tc["infra_revision"],
        "upstream_reference": tc["upstream_reference"],
        "config_hash": plan["config_hash"],
        "compiler_version": compiler_version,
        "generator": plan["toolchain"]["generator"],
        "build_type": plan["toolchain"]["build_type"],
        "cuda_version": plan["cuda"]["major_version"],
        "cuda_major": plan["cuda"]["major_version"],
        "cuda_toolkit": plan["cuda"]["toolkit_version"],
        "cuda_architectures": plan["effective_cuda_architectures"],
        "min_driver_minor_compat": plan["cuda"]["min_driver_minor_compat"],
        "runtime_dlls": plan["cuda"]["runtime_dlls"],
        "runtime_components": runtime_components or {},
        "cmake_options": plan["cmake_options"],
        "features": pkg.get("features", {}),
        "ccache_stats": ccache_stats or {},
        "artifacts": artifacts,
        "license": pkg.get("license", "MIT"),
    }


def analyze_ninja_ccache_split(
    build_dir: Path,
    total_hits: int,
    total_misses: int,
    cuda_ccache_used: bool = True,
) -> dict[str, int]:
    """Split aggregate ccache hits/misses across C/C++ and CUDA using Ninja build rules and .ninja_log."""
    c_cxx_objs: set[str] = set()
    cuda_objs: set[str] = set()

    for ninja_name in ("CMakeFiles/impl-Release.ninja", "build-Release.ninja", "build.ninja"):
        ninja_file = build_dir / ninja_name
        if not ninja_file.is_file():
            continue
        for line in ninja_file.read_text(encoding="utf-8", errors="replace").splitlines():
            m = re.match(r"^build\s+(.+?):\s+(C|CXX|CUDA)_COMPILER__", line)
            if not m:
                continue
            obj = m.group(1).strip().replace("$ ", " ").replace("\\", "/").lower()
            lang = m.group(2)
            if lang == "CUDA":
                cuda_objs.add(obj)
            else:
                c_cxx_objs.add(obj)

    durations_ms: dict[str, int] = {}
    ninja_log = build_dir / ".ninja_log"
    use_log_fallback = not c_cxx_objs and not cuda_objs
    if ninja_log.is_file():
        for line in ninja_log.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) >= 4:
                try:
                    elapsed = int(parts[1]) - int(parts[0])
                except ValueError:
                    continue
                out_obj = parts[3].strip().replace("\\", "/").lower()
                durations_ms[out_obj] = elapsed
                if use_log_fallback:
                    if out_obj.endswith(".cu.obj") or out_obj.endswith(".cu.o"):
                        cuda_objs.add(out_obj)
                    elif out_obj.endswith((".c.obj", ".cpp.obj", ".cc.obj", ".cxx.obj", ".c.o", ".cpp.o")):
                        c_cxx_objs.add(out_obj)

    if durations_ms and not use_log_fallback:
        built_objs = set(durations_ms.keys())
        c_cxx_matched = c_cxx_objs.intersection(built_objs)
        cuda_matched = cuda_objs.intersection(built_objs)
        if c_cxx_matched or cuda_matched:
            c_cxx_objs = c_cxx_matched
            cuda_objs = cuda_matched

    n_ccxx = len(c_cxx_objs)
    n_cuda = len(cuda_objs) if cuda_ccache_used else 0

    if n_ccxx == 0 and n_cuda == 0:
        return {
            "c_cxx_hits": 0,
            "c_cxx_misses": 0,
            "c_cxx_uncacheable": 0,
            "cuda_hits": 0,
            "cuda_misses": 0,
            "cuda_uncacheable": 0,
        }

    if total_misses == 0 and total_hits > 0:
        return {
            "c_cxx_hits": n_ccxx,
            "c_cxx_misses": 0,
            "c_cxx_uncacheable": 0,
            "cuda_hits": n_cuda,
            "cuda_misses": 0,
            "cuda_uncacheable": 0,
        }

    if total_hits == 0 and total_misses > 0:
        return {
            "c_cxx_hits": 0,
            "c_cxx_misses": n_ccxx,
            "c_cxx_uncacheable": 0,
            "cuda_hits": 0,
            "cuda_misses": n_cuda,
            "cuda_uncacheable": 0,
        }

    # Partial warm build: inspect .ninja_log elapsed ms per CUDA object (nvcc fatbin compilation > 2000ms)
    cuda_hits = 0
    cuda_misses = 0
    if cuda_ccache_used and n_cuda > 0:
        for obj in cuda_objs:
            dur = durations_ms.get(obj)
            if dur is not None and dur <= 2000:
                cuda_hits += 1
            else:
                cuda_misses += 1
        cuda_hits = min(cuda_hits, total_hits)
        cuda_misses = n_cuda - cuda_hits

    c_cxx_hits = min(n_ccxx, max(0, total_hits - cuda_hits))
    c_cxx_misses = max(0, n_ccxx - c_cxx_hits)
    return {
        "c_cxx_hits": c_cxx_hits,
        "c_cxx_misses": c_cxx_misses,
        "c_cxx_uncacheable": 0,
        "cuda_hits": cuda_hits,
        "cuda_misses": cuda_misses,
        "cuda_uncacheable": 0,
    }


def parse_ccache_logfile(log_path: Path) -> dict[str, int]:
    """Parse a ccache log file and split cache hits/misses between C/C++ and CUDA (nvcc)."""
    counts = {
        "c_cxx_hits": 0,
        "c_cxx_misses": 0,
        "c_cxx_uncacheable": 0,
        "cuda_hits": 0,
        "cuda_misses": 0,
        "cuda_uncacheable": 0,
    }
    if not log_path.is_file():
        return counts

    pid_lang: dict[str, str] = {}
    pid_outcome: dict[str, str] = {}
    line_re = re.compile(r"^\[[^\]]+\s+(\d+)\]\s+(.*)$")
    for raw_line in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
        m = line_re.match(raw_line)
        if not m:
            continue
        pid, body = m.group(1), m.group(2)
        lower = body.lower()
        if body.startswith("Compiler type:"):
            if "nvcc" in lower:
                pid_lang[pid] = "cuda"
            elif pid not in pid_lang:
                pid_lang[pid] = "c_cxx"
        elif body.startswith("Source file:"):
            if re.search(r"\.cu(?:\s|$|['\"])", lower):
                pid_lang[pid] = "cuda"
            elif pid not in pid_lang:
                pid_lang[pid] = "c_cxx"
        elif body.startswith("Command line:"):
            if "nvcc" in lower or re.search(r"\.cu\b", lower) or " -x cu " in lower:
                pid_lang[pid] = "cuda"
            elif pid not in pid_lang:
                pid_lang[pid] = "c_cxx"
        elif body.startswith("Result:"):
            result = body.split(":", 1)[1].strip().lower()
            if "hit" in result:
                pid_outcome[pid] = "hits"
            elif "miss" in result and pid_outcome.get(pid) != "hits":
                pid_outcome[pid] = "misses"
            elif result not in ("called_for_link", "called_for_preprocessing") and pid not in pid_outcome:
                pid_outcome[pid] = "uncacheable"

    for pid, outcome in pid_outcome.items():
        lang = pid_lang.get(pid, "c_cxx")
        counts[f"{lang}_{outcome}"] += 1
    return counts


def render_step_summary(meta: dict[str, Any]) -> str:
    """Format an actionable GitHub Actions job summary markdown block."""
    ccache = meta.get("ccache_stats") or {}
    hits = int(ccache.get("hits", 0) or 0)
    misses = int(ccache.get("misses", 0) or 0)
    total_calls = hits + misses
    hit_rate = f"{(hits / total_calls) * 100:.1f}%" if total_calls > 0 else "n/a"

    lang_breakdown = ""
    if any(k in ccache for k in ("c_cxx_hits", "c_cxx_misses", "cuda_hits", "cuda_misses")):
        lang_breakdown = (
            f" (C/C++ `{ccache.get('c_cxx_hits', 0)}/{ccache.get('c_cxx_misses', 0)}`, "
            f"CUDA `{ccache.get('cuda_hits', 0)}/{ccache.get('cuda_misses', 0)}`, "
            f"CUDA uncacheable `{ccache.get('cuda_uncacheable', 0)}`)"
        )

    artifacts = meta.get("artifacts") or {}
    art_text = ", ".join(
        f"`{name}` ({info.get('size_bytes', 0) / (1024 * 1024):.1f} MiB)"
        for name, info in sorted(artifacts.items())
    ) or "n/a"

    lines = [
        f"## Build & Provenance Summary: `{meta.get('package_id')}`",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| Decision / Reason | `{meta.get('decision_reason', 'build')}` |",
        f"| Package Version / Tag | `{meta.get('version')}` (`{meta.get('tag')}`) |",
        f"| Upstream Commit | `{meta.get('upstream_repo')}` @ `{meta.get('upstream_commit')}` |",
        f"| Infra Config Hash | `{str(meta.get('config_hash', ''))[:16]}...` (infra rev `{meta.get('infra_revision')}`) |",
        f"| Compiler | `{meta.get('compiler_version', 'MSVC')}` |",
        f"| CUDA Major / Toolkit | `CUDA {meta.get('cuda_major')}` (Toolkit `{meta.get('cuda_toolkit')}`) |",
        f"| CUDA Architectures | `{meta.get('cuda_architectures')}` |",
        f"| Shared Dependency Caches | CUDA=`{ccache.get('cuda_cache_hit', 'unknown')}` ({ccache.get('cuda_setup_s', 'n/a')} s) / BoringSSL=`{ccache.get('bssl_cache_hit', 'unknown')}` ({ccache.get('bssl_setup_s', 'n/a')} s) |",
        f"| ccache Restore / Stats | restored=`{ccache.get('cache_hit', 'unknown')}` / hits=`{hits}` misses=`{misses}` ({hit_rate}){lang_breakdown} size=`{ccache.get('cache_size', 'n/a')}` |",
        f"| Build / Validation | `{meta.get('validation_status', 'ok')}` ({meta.get('build_duration_s', 'n/a')} s compile) |",
        f"| Packaged Artifacts | {art_text} |",
        f"| Publication / Promotion | `{meta.get('publish_status', 'n/a')}` |",
        "",
    ]
    return "\n".join(lines)


def _write_github_output(path: Path, mapping: dict[str, Any]) -> None:
    with path.open("a", encoding="utf-8") as fh:
        for k, v in mapping.items():
            s = str(v).lower() if isinstance(v, bool) else ("" if v is None else str(v))
            fh.write(f"{k}={s}\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="Build orchestrator and provenance manager")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_plan = sub.add_parser("plan", help="Check whether a package build is needed")
    p_plan.add_argument("--package-id", required=True)
    p_plan.add_argument("--bucket-repo", default="adil-adysh/scoop-bucket")
    p_plan.add_argument("--upstream-ref", default=None)
    p_plan.add_argument("--force-rebuild", action="store_true")
    p_plan.add_argument("--clean-build", action="store_true")
    p_plan.add_argument("--toolkit-override", default=None)
    p_plan.add_argument("--github-output", default=None)

    p_meta = sub.add_parser("write-metadata", help="Write BUILD-INFO.json, SHA256SUMS.txt, and step summary")
    p_meta.add_argument("--package-id", required=True)
    p_meta.add_argument("--upstream-commit", required=True)
    p_meta.add_argument("--build-number", type=int, required=True)
    p_meta.add_argument("--version", required=True)
    p_meta.add_argument("--tag", required=True)
    p_meta.add_argument("--rebuild-number", type=int, default=0)
    p_meta.add_argument("--compiler-version", required=True)
    p_meta.add_argument("--infra-commit", required=True)
    p_meta.add_argument("--dist-dir", required=True)
    p_meta.add_argument("--provenance-file", default=None)
    p_meta.add_argument("--ccache-stats-json", default=None)
    p_meta.add_argument("--decision-reason", default="build")
    p_meta.add_argument("--build-duration-s", default="n/a")
    p_meta.add_argument("--validation-status", default="passed")
    p_meta.add_argument("--publish-status", default="staged")
    p_meta.add_argument("--toolkit-override", default=None)
    p_meta.add_argument("--summary-file", default=None)

    p_cc = sub.add_parser("parse-ccache-log", help="Parse ccache log file for C/C++ vs CUDA stats")
    p_cc.add_argument("--log-file", required=True)

    p_ninja = sub.add_parser("analyze-ninja-ccache", help="Split ccache hits/misses via Ninja build rules and .ninja_log")
    p_ninja.add_argument("--build-dir", required=True)
    p_ninja.add_argument("--hits", type=int, required=True)
    p_ninja.add_argument("--misses", type=int, required=True)
    p_ninja.add_argument("--cuda-ccache", default="true")

    args = parser.parse_args()
    if args.cmd == "analyze-ninja-ccache":
        print(
            json.dumps(
                analyze_ninja_ccache_split(
                    Path(args.build_dir),
                    total_hits=args.hits,
                    total_misses=args.misses,
                    cuda_ccache_used=str(args.cuda_ccache).lower() == "true",
                )
            )
        )
        return
    if args.cmd == "parse-ccache-log":
        print(json.dumps(parse_ccache_logfile(Path(args.log_file))))
        return
    if args.cmd == "plan":
        res = evaluate_build_necessity(
            package_id=args.package_id,
            bucket_repo=args.bucket_repo,
            upstream_ref=args.upstream_ref or None,
            force_rebuild=args.force_rebuild,
            clean_build=args.clean_build,
            toolkit_override=args.toolkit_override or None,
        )
        if args.github_output:
            _write_github_output(Path(args.github_output), res)
        print(json.dumps(res, indent=2))
        return

    dist = Path(args.dist_dir)
    zips = sorted(dist.glob("*.zip"))
    ccache_stats = json.loads(args.ccache_stats_json) if args.ccache_stats_json else {}
    rt_comp = {}
    if args.provenance_file and Path(args.provenance_file).is_file():
        rt_comp = json.loads(Path(args.provenance_file).read_text(encoding="utf-8"))

    info = build_provenance(
        package_id=args.package_id,
        upstream_commit=args.upstream_commit,
        build_number=args.build_number,
        version=args.version,
        tag=args.tag,
        rebuild_number=args.rebuild_number,
        compiler_version=args.compiler_version,
        infra_commit=args.infra_commit,
        artifact_paths=zips,
        ccache_stats=ccache_stats,
        runtime_components=rt_comp,
        toolkit_override=args.toolkit_override or None,
    )
    info_json = json.dumps(info, indent=2) + "\n"
    (dist / "BUILD-INFO.json").write_text(info_json, encoding="utf-8")

    sums = [f"{info['artifacts'][z.name]['sha256']}  {z.name}" for z in zips]
    (dist / "SHA256SUMS.txt").write_text("\n".join(sums) + "\n", encoding="utf-8")

    summary_payload = dict(
        info,
        decision_reason=args.decision_reason,
        build_duration_s=args.build_duration_s,
        validation_status=args.validation_status,
        publish_status=args.publish_status,
    )
    summary_md = render_step_summary(summary_payload)
    if args.summary_file:
        with Path(args.summary_file).open("a", encoding="utf-8") as fh:
            fh.write(summary_md + "\n")
    print(summary_md)


if __name__ == "__main__":
    main()
