#!/usr/bin/env python3
"""Check ggml-org/llama.cpp for relevant Windows CUDA build/cache infrastructure updates."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import sys
import urllib.request
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from toolchain_config import load_toolchain_config


def default_json_fetcher(url: str, timeout: int = 30) -> Any:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "scoop-bucket-upstream-infra-check/1.0",
    }
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


def default_text_fetcher(url: str, timeout: int = 30) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "scoop-bucket-upstream-infra-check/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def detect_upstream_cuda_versions(workflow_text: str) -> list[str]:
    """Extract active CUDA 13.x versions referenced in upstream windows-cuda workflow matrices."""
    return sorted(set(re.findall(r"cuda:\s*['\"]?(13\.\d+(?:\.\d+)?)['\"]?", workflow_text)))


def _minor_tuple(version_str: str) -> tuple[int, int]:
    parts = version_str.split(".")
    return (int(parts[0]), int(parts[1]))


def check_upstream_infra(
    json_fetcher=None,
    text_fetcher=None,
) -> dict[str, Any]:
    """Compare pinned upstream_reference against upstream master for watched build files."""
    jf = json_fetcher or default_json_fetcher
    tf = text_fetcher or default_text_fetcher

    tc = load_toolchain_config()
    ref = tc["upstream_reference"]
    repo = ref["repo"]
    branch = ref["branch"]
    base_sha = ref["commit"]
    watched = set(ref["watched_paths"])

    head_info = jf(f"https://api.github.com/repos/{repo}/commits/{branch}")
    head_sha = head_info["sha"]

    changed_watched: list[dict[str, str]] = []
    if head_sha != base_sha:
        cmp_data = jf(f"https://api.github.com/repos/{repo}/compare/{base_sha}...{head_sha}")
        for f in cmp_data.get("files", []):
            fname = f.get("filename", "")
            if fname in watched:
                changed_watched.append({"filename": fname, "status": f.get("status", "modified")})

    workflow_texts: list[str] = []
    for path in (".github/workflows/release.yml", ".github/workflows/build-cuda-windows.yml"):
        try:
            workflow_texts.append(tf(f"https://raw.githubusercontent.com/{repo}/{head_sha}/{path}"))
        except OSError:
            pass
    upstream_cuda_13 = detect_upstream_cuda_versions("\n".join(workflow_texts))
    cur_minor = _minor_tuple(tc["cuda"]["toolkit_version"])
    toolkit_upgrade_candidate = any(_minor_tuple(v) > cur_minor for v in upstream_cuda_13)

    return {
        "upstream_repo": repo,
        "pinned_commit": base_sha,
        "upstream_head": head_sha,
        "up_to_date": head_sha == base_sha or len(changed_watched) == 0,
        "changed_watched_files": changed_watched,
        "current_toolkit": tc["cuda"]["toolkit_version"],
        "upstream_cuda_13_versions": upstream_cuda_13,
        "toolkit_upgrade_candidate": toolkit_upgrade_candidate,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Monitor upstream llama.cpp Windows CUDA CI changes")
    parser.add_argument("--summary-file", default=None)
    parser.add_argument("--github-output", default=None)
    args = parser.parse_args()

    res = check_upstream_infra()
    if args.github_output:
        with Path(args.github_output).open("a", encoding="utf-8") as fh:
            fh.write(f"upstream_head={res['upstream_head']}\n")
            fh.write(f"changed_count={len(res['changed_watched_files'])}\n")
            fh.write(f"toolkit_upgrade_candidate={str(res['toolkit_upgrade_candidate']).lower()}\n")
            fh.write(f"upstream_cuda_versions={','.join(res['upstream_cuda_13_versions'])}\n")

    if args.summary_file:
        lines = [
            "## Upstream `ggml-org/llama.cpp` Infrastructure Sync Check",
            "",
            f"- Pinned reference: `{res['pinned_commit']}`",
            f"- Upstream `master`: `{res['upstream_head']}`",
            f"- Current CUDA toolkit: `{res['current_toolkit']}` | Upstream CUDA 13 matrix: `{', '.join(res['upstream_cuda_13_versions']) or 'none'}`",
            f"- Toolkit upgrade candidate detected: `{res['toolkit_upgrade_candidate']}`",
            f"- Changed watched files: `{len(res['changed_watched_files'])}`",
        ]
        for item in res["changed_watched_files"]:
            lines.append(f"  - `{item['filename']}` ({item['status']})")
        with Path(args.summary_file).open("a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")

    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
