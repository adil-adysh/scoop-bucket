#!/usr/bin/env python3
"""Enforce per-category and repository-wide GitHub Actions cache storage budgets."""

from __future__ import annotations

import argparse
from collections import defaultdict
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from toolchain_config import load_toolchain_config

GIB = 1024 * 1024 * 1024


def classify_cache_key(key: str) -> str:
    """Map a cache key string to a managed budget category (or 'unrelated')."""
    lower = (key or "").lower()
    if lower.startswith("cuda-toolkit-"):
        return "shared_cuda"
    if lower.startswith("ccache-scion-") or lower.startswith("scion-"):
        return "scion_ccache"
    if lower.startswith("ccache-strata-") or lower.startswith("strata-"):
        return "strata_ccache"
    if lower.startswith("deps-") or lower.startswith("boringssl-"):
        return "shared_deps"
    if lower.startswith("fixtures-") or lower.startswith("scoop-installer-"):
        return "test_fixtures"
    return "unrelated"


def plan_cache_pruning(
    caches: list[dict[str, Any]],
    budgets_gb: dict[str, float],
    target_aggregate_gb: float = 8.0,
    min_keep_per_category: int = 1,
) -> dict[str, Any]:
    """Select oldest managed caches to evict without touching 'unrelated' workflow caches."""
    by_cat: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for c in caches:
        cat = classify_cache_key(c.get("key", ""))
        item = dict(c, category=cat, size_in_bytes=int(c.get("size_in_bytes", 0)))
        by_cat[cat].append(item)

    for items in by_cat.values():
        items.sort(key=lambda x: x.get("created_at") or "")

    to_delete_ids: set[int] = set()
    deletions: list[dict[str, Any]] = []

    # Step 1: enforce per-category cap, keeping oldest-first pruning while preserving >= min_keep when feasible.
    for cat, cap_gb in budgets_gb.items():
        items = by_cat.get(cat, [])
        cap_bytes = int(cap_gb * GIB)
        cat_total = sum(i["size_in_bytes"] for i in items)
        idx = 0
        while cat_total > cap_bytes and idx < len(items):
            remaining_count = len(items) - idx
            if remaining_count <= min_keep_per_category and items[idx]["size_in_bytes"] <= cap_bytes:
                break
            victim = items[idx]
            to_delete_ids.add(victim["id"])
            deletions.append(victim)
            cat_total -= victim["size_in_bytes"]
            idx += 1

    # Step 2: enforce aggregate repository target (< target_aggregate_gb), oldest managed first.
    target_bytes = int(target_aggregate_gb * GIB)
    all_total = sum(int(c.get("size_in_bytes", 0)) for c in caches if c.get("id") not in to_delete_ids)
    if all_total > target_bytes:
        managed_candidates = [
            dict(c, category=classify_cache_key(c.get("key", "")))
            for c in caches
            if c.get("id") not in to_delete_ids and classify_cache_key(c.get("key", "")) != "unrelated"
        ]
        managed_candidates.sort(key=lambda x: x.get("created_at") or "")
        remaining_by_cat = {
            cat: sum(1 for i in items if i["id"] not in to_delete_ids)
            for cat, items in by_cat.items()
        }
        for victim in managed_candidates:
            if all_total <= target_bytes:
                break
            cat = victim["category"]
            if remaining_by_cat.get(cat, 0) <= min_keep_per_category:
                continue
            to_delete_ids.add(victim["id"])
            deletions.append(victim)
            remaining_by_cat[cat] -= 1
            all_total -= int(victim.get("size_in_bytes", 0))

    category_summary = {}
    for cat, items in by_cat.items():
        kept = [i for i in items if i["id"] not in to_delete_ids]
        category_summary[cat] = {
            "count": len(kept),
            "bytes": sum(i["size_in_bytes"] for i in kept),
            "budget_gb": budgets_gb.get(cat),
        }

    return {
        "before_bytes": sum(int(c.get("size_in_bytes", 0)) for c in caches),
        "after_bytes": sum(int(c.get("size_in_bytes", 0)) for c in caches if c.get("id") not in to_delete_ids),
        "target_aggregate_bytes": target_bytes,
        "deletions": deletions,
        "categories": category_summary,
    }


def fetch_repo_caches(repo: str) -> list[dict[str, Any]]:
    raw = subprocess.check_output(
        ["gh", "api", "--paginate", f"repos/{repo}/actions/caches?per_page=100"],
        text=True,
    )
    caches: list[dict[str, Any]] = []
    # gh --paginate may concatenate multiple JSON objects if paginated
    decoder = json.JSONDecoder()
    pos = 0
    while pos < len(raw):
        while pos < len(raw) and raw[pos].isspace():
            pos += 1
        if pos >= len(raw):
            break
        obj, pos = decoder.raw_decode(raw, pos)
        caches.extend(obj.get("actions_caches", []))
    return caches


def main() -> None:
    parser = argparse.ArgumentParser(description="Enforce GitHub Actions cache budgets")
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", "adil-adysh/scoop-bucket"))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--summary-file", default=None)
    args = parser.parse_args()

    tc = load_toolchain_config()
    cache_cfg = tc["cache"]
    caches = fetch_repo_caches(args.repo)
    plan = plan_cache_pruning(
        caches,
        budgets_gb=cache_cfg["budgets_gb"],
        target_aggregate_gb=cache_cfg["target_aggregate_gb"],
    )

    for d in plan["deletions"]:
        if args.dry_run:
            print(f"[DRY-RUN] Would prune {d['category']} cache id={d['id']} key={d['key']} ({d['size_in_bytes']} B)")
        else:
            print(f"Pruning {d['category']} cache id={d['id']} key={d['key']} ({d['size_in_bytes']} B)")
            subprocess.run(["gh", "cache", "delete", "--repo", args.repo, str(d["id"])], check=False)

    if args.summary_file:
        lines = [
            "### Cache Storage Budget Status",
            "",
            f"- Aggregate projected usage: **{plan['after_bytes'] / GIB:.3f} GiB** / **{cache_cfg['target_aggregate_gb']:.1f} GiB** target cap (`{cache_cfg['actions_quota_gb']:.0f} GiB` free allowance)",
            f"- Pruned entries this run: `{len(plan['deletions'])}`",
            "",
            "| Category | Active Caches | Size (MiB) | Budget (GiB) |",
            "|---|---:|---:|---:|",
        ]
        for cat, stats in sorted(plan["categories"].items()):
            mib = stats["bytes"] / (1024 * 1024)
            b_str = f"{stats['budget_gb']:.1f}" if stats["budget_gb"] is not None else "n/a"
            lines.append(f"| `{cat}` | {stats['count']} | {mib:.1f} | {b_str} |")
        with Path(args.summary_file).open("a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n\n")

    print(json.dumps({"before_bytes": plan["before_bytes"], "after_bytes": plan["after_bytes"], "pruned": len(plan["deletions"])}, indent=2))


if __name__ == "__main__":
    main()
