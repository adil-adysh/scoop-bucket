import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
import unittest.mock
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))

import build_orchestrator as orch
import check_upstream_infra as infra
import cuda_toolkit_provision as cu_prov
import enforce_cache_budget as budget
import package_build_artifacts as pack
import toolchain_config as tc_cfg


def _make_fake_redist_zip(prefix: str, entries: dict[str, bytes]) -> tuple[bytes, str]:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel, data in entries.items():
            zf.writestr(f"{prefix}/{rel}", data)
    raw = buf.getvalue()
    return raw, hashlib.sha256(raw).hexdigest()


class TestCudaToolchainAndOrchestration(unittest.TestCase):
    def test_toolchain_and_package_plan_determinism_and_overrides(self):
        tc = tc_cfg.load_toolchain_config()
        pkgs = tc_cfg.load_packages_config()
        self.assertEqual(tc["cuda"]["major_version"], "13")
        self.assertEqual(tc["cuda"]["toolkit_version"], "13.5.0")
        self.assertIn("120a-real", tc["cuda"]["architectures"])
        self.assertLessEqual(tc["cache"]["target_aggregate_gb"], 8.0)

        scion_a = tc_cfg.resolve_package_plan("llama-cpp-scion-cuda", tc, pkgs)
        scion_b = tc_cfg.resolve_package_plan("llama-cpp-scion-cuda", tc, pkgs)
        self.assertEqual(scion_a["config_hash"], scion_b["config_hash"])

        scion_13_3 = tc_cfg.resolve_package_plan(
            "llama-cpp-scion-cuda", tc, pkgs, toolkit_override="13.3.1"
        )
        self.assertNotEqual(scion_a["config_hash"], scion_13_3["config_hash"])
        self.assertNotEqual(scion_a["ccache_key"], scion_13_3["ccache_key"])

        strata_plan = tc_cfg.resolve_package_plan("strata", tc, pkgs)
        self.assertEqual(strata_plan["package"]["source_subdir"], "engine")
        self.assertIn("120-real", strata_plan["effective_cuda_architectures"])
        self.assertEqual(strata_plan["cuda"]["toolkit_version"], scion_a["cuda"]["toolkit_version"])

    def test_cuda_redist_plan_verification_and_zip_slip_rejection(self):
        manifest = {
            "cuda_cudart": {
                "version": "13.5.37",
                "windows-x86_64": {
                    "relative_path": "cuda_cudart/windows-x86_64/cuda_cudart-13.5.37.zip",
                    "sha256": "a" * 64,
                },
            },
            "cuda_nvcc": {
                "version": "13.5.37",
                "windows-x86_64": {
                    "relative_path": "cuda_nvcc/windows-x86_64/cuda_nvcc-13.5.37.zip",
                    "sha256": "b" * 64,
                },
            },
        }
        plan = cu_prov.compute_redist_plan(manifest, ["cuda_cudart", "cuda_nvcc"])
        self.assertEqual(len(plan["components"]), 2)
        self.assertEqual(len(plan["components_hash"]), 16)

        with self.assertRaises(ValueError):
            cu_prov.compute_redist_plan(manifest, ["cuda_cudart", "missing_pkg"])

        good_zip, _sha = _make_fake_redist_zip("cuda_cudart-archive", {"bin/x64/cudart64_13.dll": b"dll"})
        evil_zip, _esha = _make_fake_redist_zip("cuda_cudart-archive", {"../../evil.txt": b"bad"})
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            gz = t / "good.zip"
            gz.write_bytes(good_zip)
            out_dir = t / "cuda"
            cu_prov._safe_extract_component_zip(gz, out_dir)
            self.assertTrue((out_dir / "bin" / "x64" / "cudart64_13.dll").is_file())

            ez = t / "evil.zip"
            ez.write_bytes(evil_zip)
            with self.assertRaises(ValueError):
                cu_prov._safe_extract_component_zip(ez, out_dir)

    def test_build_orchestrator_decisions(self):
        plan = tc_cfg.resolve_package_plan("llama-cpp-scion-cuda")
        cur_hash = plan["config_hash"]
        commit_sha = "6c727e0bccd530dd4cf10ac13bc6b3c219d9f243"
        build_info_url = "https://example.invalid/BUILD-INFO.json"

        def make_fetcher(releases, build_info):
            def _fetch(url):
                if "/commits/" in url:
                    return {"sha": commit_sha}
                if "/releases?" in url:
                    return releases
                if url == build_info_url:
                    return build_info
                raise AssertionError(f"Unexpected URL: {url}")

            return _fetch

        full_assets = [
            {"name": "llama-scion-b12397-6c727e0-bin-win-cuda-13-x64.zip", "browser_download_url": "u1"},
            {"name": "cudart-llama-bin-win-cuda-13-x64.zip", "browser_download_url": "u2"},
            {"name": "BUILD-INFO.json", "browser_download_url": build_info_url},
            {"name": "SHA256SUMS.txt", "browser_download_url": "u4"},
        ]
        rel = {"tag_name": "scion-b12397-6c727e0", "draft": False, "prerelease": False, "assets": full_assets}

        # 1. Unchanged upstream commit + unchanged config_hash -> skip
        d_skip = orch.evaluate_build_necessity(
            "llama-cpp-scion-cuda",
            json_fetcher=make_fetcher([rel], {"upstream_commit": commit_sha, "config_hash": cur_hash, "rebuild_number": 0}),
        )
        self.assertFalse(d_skip["should_build"])
        self.assertEqual(d_skip["reason"], "pinned_up_to_date")

        # 2. Pinned package skips config_hash-only rebuild when upstream commit matches
        d_pinned = orch.evaluate_build_necessity(
            "llama-cpp-scion-cuda",
            json_fetcher=make_fetcher([rel], {"upstream_commit": commit_sha, "config_hash": "oldhash", "rebuild_number": 0}),
        )
        self.assertFalse(d_pinned["should_build"])
        self.assertEqual(d_pinned["reason"], "pinned_up_to_date")

        # 2b. Branch-tracked package with changed toolchain/config hash -> rebuild_number=1
        branch_pkgs = json.loads(json.dumps(tc_cfg.load_packages_config()))
        branch_pkgs["llama-cpp-scion-cuda"]["revision_policy"]["mode"] = "branch"
        with unittest.mock.patch.object(orch, "load_packages_config", return_value=branch_pkgs):
            d_tc = orch.evaluate_build_necessity(
                "llama-cpp-scion-cuda",
                json_fetcher=make_fetcher([rel], {"upstream_commit": commit_sha, "config_hash": "oldhash", "rebuild_number": 0}),
            )
        self.assertTrue(d_tc["should_build"])
        self.assertEqual(d_tc["reason"], "toolchain_or_config_changed")
        self.assertEqual(d_tc["rebuild_number"], 1)

        # 3. New upstream commit -> rebuild_number=0
        d_new = orch.evaluate_build_necessity(
            "llama-cpp-scion-cuda",
            json_fetcher=make_fetcher([rel], {"upstream_commit": "0" * 40, "config_hash": cur_hash, "rebuild_number": 2}),
        )
        self.assertTrue(d_new["should_build"])
        self.assertEqual(d_new["reason"], "upstream_revision_changed")
        self.assertEqual(d_new["rebuild_number"], 0)

        # 4. Incomplete release assets -> rebuild
        incomplete_rel = dict(rel, assets=full_assets[:1])
        d_inc = orch.evaluate_build_necessity(
            "llama-cpp-scion-cuda",
            json_fetcher=make_fetcher([incomplete_rel], {}),
        )
        self.assertTrue(d_inc["should_build"])
        self.assertEqual(d_inc["reason"], "incomplete_release_assets")

        # 5. Force rebuild increments rebuild_number on same commit
        d_force = orch.evaluate_build_necessity(
            "llama-cpp-scion-cuda",
            force_rebuild=True,
            json_fetcher=make_fetcher([rel], {"upstream_commit": commit_sha, "config_hash": cur_hash, "rebuild_number": 1}),
        )
        self.assertTrue(d_force["should_build"])
        self.assertEqual(d_force["reason"], "manual_force_or_clean_rebuild")
        self.assertEqual(d_force["rebuild_number"], 2)

    def test_cache_budget_pruning_preserves_unrelated_and_enforces_caps(self):
        gib = budget.GIB
        caches = [
            {"id": 1, "key": "ccache-scion-old", "size_in_bytes": int(1.6 * gib), "created_at": "2026-12-01T01:00:00Z"},
            {"id": 2, "key": "ccache-scion-new", "size_in_bytes": int(1.4 * gib), "created_at": "2026-12-02T01:00:00Z"},
            {"id": 3, "key": "cuda-toolkit-win-x64-13.5", "size_in_bytes": int(1.2 * gib), "created_at": "2026-12-01T00:00:00Z"},
            {"id": 4, "key": "ccache-strata-only", "size_in_bytes": int(2.2 * gib), "created_at": "2026-12-02T02:00:00Z"},
            {"id": 99, "key": "unrelated-pr-lint-cache", "size_in_bytes": int(2.5 * gib), "created_at": "2026-11-01T00:00:00Z"},
        ]
        budgets = tc_cfg.load_toolchain_config()["cache"]["budgets_gb"]
        plan = budget.plan_cache_pruning(caches, budgets_gb=budgets, target_aggregate_gb=8.0, min_keep_per_category=1)
        deleted_ids = {d["id"] for d in plan["deletions"]}
        # id=1 pruned because scion_ccache (3.0 GB) > 2.5 GB cap; id=99 unrelated must NEVER be deleted.
        self.assertIn(1, deleted_ids)
        self.assertNotIn(2, deleted_ids)
        self.assertNotIn(99, deleted_ids)
        self.assertLessEqual(plan["after_bytes"], 8.0 * gib)

    def test_package_build_artifacts_and_forbidden_pe_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            bld = t / "build" / "bin" / "Release"
            src = t / "src"
            cu = t / "cuda" / "bin" / "x64"
            dist = t / "dist"
            bld.mkdir(parents=True)
            src.mkdir(parents=True)
            cu.mkdir(parents=True)
            (src / "LICENSE").write_text("MIT", encoding="utf-8")
            (src / "README.md").write_text("Scion", encoding="utf-8")

            pkg = tc_cfg.load_packages_config()["llama-cpp-scion-cuda"]
            for exe in pkg["required_core_exes"]:
                (bld / exe).write_bytes(b"MZ-clean\x00KERNEL32.dll\x00")
            for dll in pkg["required_bin_dlls"]:
                (bld / dll).write_bytes(b"MZ-dll\x00")
            for rdll in ("cudart64_13.dll", "cublas64_13.dll", "cublasLt64_13.dll"):
                (cu / rdll).write_bytes(b"MZ-cu\x00")

            res = pack.package_build(
                package_id="llama-cpp-scion-cuda",
                build_dir=t / "build",
                source_dir=src,
                cuda_path=t / "cuda",
                dist_dir=dist,
                upstream_commit="6c727e0bccd530dd4cf10ac13bc6b3c219d9f243",
                build_number=12397,
                version="b12397-6c727e0-r1",
                tag="scion-b12397-6c727e0-r1",
                rebuild_number=1,
                compiler_version="MSVC 19.44",
                infra_commit="deadbeef",
            )
            self.assertEqual(res["bin_zip"], "llama-scion-b12397-6c727e0-r1-bin-win-cuda-13-x64.zip")
            self.assertEqual(res["cudart_zip"], "cudart-llama-bin-win-cuda-13-x64.zip")
            self.assertTrue((dist / "BUILD-INFO.json").is_file())
            self.assertTrue((dist / "SHA256SUMS.txt").is_file())

            # Inject forbidden libssl-3-x64.dll import and verify PE scanner catches it
            (bld / "llama-cli.exe").write_bytes(b"MZ-bad\x00libssl-3-x64.dll\x00")
            with self.assertRaises(ValueError):
                pack.package_build(
                    package_id="llama-cpp-scion-cuda",
                    build_dir=t / "build",
                    source_dir=src,
                    cuda_path=t / "cuda",
                    dist_dir=dist,
                    upstream_commit="6c727e0bccd530dd4cf10ac13bc6b3c219d9f243",
                    build_number=12397,
                    version="b12397-6c727e0-r1",
                    tag="scion-b12397-6c727e0-r1",
                    rebuild_number=1,
                    compiler_version="MSVC 19.44",
                    infra_commit="deadbeef",
                )

    def test_upstream_infra_drift_detection(self):
        def fake_json(url):
            if "/commits/" in url:
                return {"sha": "f" * 40}
            if "/compare/" in url:
                return {
                    "files": [
                        {"filename": ".github/actions/windows-setup-cuda/action.yml", "status": "modified"},
                        {"filename": "docs/random.md", "status": "modified"},
                    ]
                }
            raise AssertionError(url)

        res = infra.check_upstream_infra(
            json_fetcher=fake_json,
            text_fetcher=lambda _u: "cuda: '12.4'\ncuda: '13.6'\n",
        )
        self.assertFalse(res["up_to_date"])
        self.assertEqual(len(res["changed_watched_files"]), 1)
        self.assertTrue(res["toolkit_upgrade_candidate"])
        self.assertEqual(res["upstream_cuda_13_versions"], ["13.6"])

        detected = infra.detect_upstream_cuda_versions(
            "cuda: '13.5'\ncuda: '13.6.0'\n"
        )
        self.assertEqual(detected, ["13.5", "13.6.0"])

    def test_orchestrator_tag_collision_avoidance_clean_and_validation_only(self):
        plan = tc_cfg.resolve_package_plan("llama-cpp-scion-cuda")
        cur_hash = plan["config_hash"]
        commit_sha = "6c727e0bccd530dd4cf10ac13bc6b3c219d9f243"
        releases = [
            {
                "tag_name": "scion-b12397-6c727e0-r1",
                "draft": False,
                "prerelease": False,
                "assets": [
                    {"name": "llama-scion-b12397-6c727e0-r1-bin-win-cuda-13-x64.zip", "browser_download_url": "u1"},
                    {"name": "cudart-llama-bin-win-cuda-13-x64.zip", "browser_download_url": "u2"},
                    {"name": "BUILD-INFO.json", "browser_download_url": "https://example.invalid/bi"},
                    {"name": "SHA256SUMS.txt", "browser_download_url": "u4"},
                ],
            },
            {
                "tag_name": "scion-b12397-6c727e0-r2",
                "draft": True,
                "prerelease": False,
                "assets": [],
            },
        ]

        def fetcher(url):
            if "/commits/" in url:
                return {"sha": commit_sha}
            if "/releases?" in url:
                return releases
            if url == "https://example.invalid/bi":
                return {"upstream_commit": commit_sha, "config_hash": "stale", "rebuild_number": 1}
            raise AssertionError(url)

        branch_pkgs = json.loads(json.dumps(tc_cfg.load_packages_config()))
        branch_pkgs["llama-cpp-scion-cuda"]["revision_policy"]["mode"] = "branch"
        with unittest.mock.patch.object(orch, "load_packages_config", return_value=branch_pkgs):
            d_tc = orch.evaluate_build_necessity("llama-cpp-scion-cuda", json_fetcher=fetcher)
        self.assertTrue(d_tc["should_build"])
        self.assertEqual(d_tc["rebuild_number"], 3)

        d_clean = orch.evaluate_build_necessity("llama-cpp-scion-cuda", clean_build=True, json_fetcher=fetcher)
        self.assertTrue(d_clean["should_build"])
        self.assertEqual(d_clean["reason"], "manual_force_or_clean_rebuild")
        self.assertEqual(d_clean["rebuild_number"], 3)

        d_strata = orch.evaluate_build_necessity(
            "strata",
            json_fetcher=lambda u: {"sha": "a" * 40} if "/commits/" in u else [],
        )
        self.assertTrue(d_strata["should_build"])
        self.assertEqual(d_strata["reason"], "upstream_revision_changed_or_unbuilt")

    def test_ccache_logfile_split_and_step_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_file = Path(tmp) / "ccache.log"
            log_file.write_text(
                "\n".join(
                    [
                        "[2026-12-02T18:10:00.100 101] Command line: ccache cl.exe /c foo.cpp",
                        "[2026-12-02T18:10:00.120 101] Result: direct_cache_hit",
                        "[2026-12-02T18:10:01.100 102] Command line: ccache cl.exe /c bar.c",
                        "[2026-12-02T18:10:01.200 102] Result: cache_miss",
                        "[2026-12-02T18:10:02.100 103] Command line: ccache nvcc.exe -c kernel.cu",
                        "[2026-12-02T18:10:02.110 103] Compiler type: nvcc",
                        "[2026-12-02T18:10:02.150 103] Result: direct_cache_hit",
                        "[2026-12-02T18:10:02.155 103] Result: cache_hit",
                        "[2026-12-02T18:10:03.100 104] Command line: ccache nvcc.exe -c flash.cu",
                        "[2026-12-02T18:10:03.250 104] Result: direct_cache_miss",
                        "[2026-12-02T18:10:03.260 104] Result: cache_miss",
                        "[2026-12-02T18:10:04.100 105] Command line: ccache nvcc.exe -c weird.cu",
                        "[2026-12-02T18:10:04.260 105] Result: unsupported_compiler_option",
                        "[2026-12-02T18:10:05.100 106] Command line: ccache link.exe foo.obj",
                        "[2026-12-02T18:10:05.200 106] Result: called_for_link",
                    ]
                ),
                encoding="utf-8",
            )
            counts = orch.parse_ccache_logfile(log_file)
            self.assertEqual(
                counts,
                {
                    "c_cxx_hits": 1,
                    "c_cxx_misses": 1,
                    "c_cxx_uncacheable": 0,
                    "cuda_hits": 1,
                    "cuda_misses": 1,
                    "cuda_uncacheable": 1,
                },
            )
            md = orch.render_step_summary(
                {
                    "package_id": "llama-cpp-scion-cuda",
                    "decision_reason": "upstream_revision_changed",
                    "version": "b12397-6c727e0-r1",
                    "tag": "scion-b12397-6c727e0-r1",
                    "upstream_repo": "sky-is-green/loom-llama.cpp",
                    "upstream_commit": "6c727e0bccd530dd4cf10ac13bc6b3c219d9f243",
                    "config_hash": "abcdef0123456789" * 4,
                    "infra_revision": 1,
                    "compiler_version": "Version 19.44.35230 for x64",
                    "cuda_major": "13",
                    "cuda_toolkit": "13.5.0",
                    "cuda_architectures": "75-virtual;120a-real",
                    "ccache_stats": dict(
                        counts,
                        cache_hit=True,
                        hits=2,
                        misses=2,
                        cache_size="0.5 GB",
                        cuda_cache_hit=True,
                        bssl_cache_hit=True,
                        cuda_setup_s="18",
                        bssl_setup_s="3",
                    ),
                    "artifacts": {"llama-scion.zip": {"size_bytes": 100 * 1024 * 1024}},
                    "build_duration_s": "120",
                    "validation_status": "passed",
                    "publish_status": "published",
                }
            )
            self.assertIn("C/C++ `1/1`", md)
            self.assertIn("CUDA `1/1`", md)
            self.assertIn("50.0%", md)
            self.assertIn("100.0 MiB", md)

            bld_dir = Path(tmp) / "build"
            bld_dir.mkdir()
            (bld_dir / "build-Release.ninja").write_text(
                "\n".join(
                    [
                        "build a.cpp.obj: CXX_COMPILER__strata_Release ../a.cpp",
                        "build b.c.obj: C_COMPILER__strata_Release ../b.c",
                        "build c.cu.obj: CUDA_COMPILER__strata_Release ../c.cu",
                        "build d.cu.obj: CUDA_COMPILER__strata_Release ../d.cu",
                        "build unbuilt_other.cpp.obj: CXX_COMPILER__other_Release ../other.cpp",
                    ]
                ),
                encoding="utf-8",
            )
            (bld_dir / ".ninja_log").write_text(
                "\n".join(
                    [
                        "# ninja log v5",
                        "0\t100\t0\ta.cpp.obj\t1",
                        "0\t120\t0\tb.c.obj\t2",
                        "0\t180\t0\tc.cu.obj\t3",
                        "0\t25000\t0\td.cu.obj\t4",
                    ]
                ),
                encoding="utf-8",
            )
            split_warm = orch.analyze_ninja_ccache_split(bld_dir, total_hits=4, total_misses=0, cuda_ccache_used=True)
            self.assertEqual(split_warm["c_cxx_hits"], 2)
            self.assertEqual(split_warm["cuda_hits"], 2)
            split_partial = orch.analyze_ninja_ccache_split(bld_dir, total_hits=3, total_misses=1, cuda_ccache_used=True)
            self.assertEqual(split_partial["c_cxx_hits"], 2)
            self.assertEqual(split_partial["cuda_hits"], 1)
            self.assertEqual(split_partial["cuda_misses"], 1)

            # Fallback to .ninja_log when impl-Release.ninja is not mocked
            (bld_dir / "build-Release.ninja").unlink()
            split_fallback = orch.analyze_ninja_ccache_split(bld_dir, total_hits=4, total_misses=0, cuda_ccache_used=True)
            self.assertEqual(split_fallback["c_cxx_hits"], 2)
            self.assertEqual(split_fallback["cuda_hits"], 2)

    def test_package_build_missing_required_dll_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            bld = t / "build" / "bin" / "Release"
            src = t / "src"
            cu = t / "cuda" / "bin" / "x64"
            dist = t / "dist"
            bld.mkdir(parents=True)
            src.mkdir(parents=True)
            cu.mkdir(parents=True)
            pkg = tc_cfg.load_packages_config()["llama-cpp-scion-cuda"]
            for exe in pkg["required_core_exes"]:
                (bld / exe).write_bytes(b"MZ-clean\x00")
            # Intentionally omit ggml-cuda.dll
            for dll in pkg["required_bin_dlls"]:
                if dll != "ggml-cuda.dll":
                    (bld / dll).write_bytes(b"MZ-dll\x00")
            for rdll in ("cudart64_13.dll", "cublas64_13.dll", "cublasLt64_13.dll"):
                (cu / rdll).write_bytes(b"MZ-cu\x00")

            with self.assertRaises(FileNotFoundError):
                pack.package_build(
                    package_id="llama-cpp-scion-cuda",
                    build_dir=t / "build",
                    source_dir=src,
                    cuda_path=t / "cuda",
                    dist_dir=dist,
                    upstream_commit="6c727e0bccd530dd4cf10ac13bc6b3c219d9f243",
                    build_number=12397,
                    version="b12397-6c727e0-r1",
                    tag="scion-b12397-6c727e0-r1",
                    rebuild_number=1,
                    compiler_version="MSVC 19.44",
                    infra_commit="deadbeef",
                )

    def test_cache_budget_empty_recovery(self):
        budgets = tc_cfg.load_toolchain_config()["cache"]["budgets_gb"]
        plan = budget.plan_cache_pruning([], budgets_gb=budgets, target_aggregate_gb=8.0)
        self.assertEqual(plan["before_bytes"], 0)
        self.assertEqual(plan["after_bytes"], 0)
        self.assertEqual(plan["deletions"], [])


if __name__ == "__main__":
    unittest.main()
