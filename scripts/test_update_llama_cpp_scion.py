import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))

import update_llama_cpp_scion as updater


def build_zip_bytes(entries: dict[str, bytes]) -> tuple[bytes, str]:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in entries.items():
            zf.writestr(name, content)
    data = buf.getvalue()
    return data, hashlib.sha256(data).hexdigest()


def make_default_archives(version: str = "b12397-6c727e0", extra_bin: dict[str, bytes] | None = None):
    bin_entries: dict[str, bytes] = {}
    for exe in updater.DEFAULT_BIN_EXES:
        bin_entries[exe] = b"exe"
    for dll in updater.REQUIRED_BIN_DLLS:
        bin_entries[dll] = b"dll"
    bin_entries["BUILD-INFO.json"] = json.dumps(
        {
            "version": version,
            "cuda_version": updater.CUDA_VARIANT,
            "upstream_commit": "6c727e0bccd530dd4cf10ac13bc6b3c219d9f243",
        }
    ).encode("utf-8")
    if extra_bin:
        bin_entries.update(extra_bin)

    cudart_entries = {dll: b"cuda-dll" for dll in updater.REQUIRED_CUDART_DLLS}

    bin_bytes, bin_sha = build_zip_bytes(bin_entries)
    cudart_bytes, cudart_sha = build_zip_bytes(cudart_entries)
    return (bin_bytes, bin_sha), (cudart_bytes, cudart_sha)


def make_release(
    tag: str = "scion-b12397-6c727e0",
    bin_sha: str = "a" * 64,
    cudart_sha: str = "b" * 64,
    bin_url: str | None = None,
    cudart_url: str | None = None,
    draft: bool = False,
    prerelease: bool = False,
    cuda_label: str | None = None,
) -> dict:
    version = tag.removeprefix("scion-")
    lbl = cuda_label or updater.CUDA_VARIANT
    bin_name = f"llama-scion-{version}-bin-win-cuda-{lbl}-{updater.ARCH}.zip"
    cudart_name = f"cudart-llama-bin-win-cuda-{lbl}-{updater.ARCH}.zip"
    return {
        "tag_name": tag,
        "draft": draft,
        "prerelease": prerelease,
        "assets": [
            {
                "name": bin_name,
                "browser_download_url": bin_url or f"{updater.ASSET_HOST}{tag}/{bin_name}",
                "digest": f"sha256:{bin_sha}" if bin_sha is not None else "",
            },
            {
                "name": cudart_name,
                "browser_download_url": cudart_url or f"{updater.ASSET_HOST}{tag}/{cudart_name}",
                "digest": f"sha256:{cudart_sha}" if cudart_sha is not None else "",
            },
        ],
    }


def make_downloader(bin_bytes: bytes, cudart_bytes: bytes):
    def _downloader(url, dest_file):
        payload = bin_bytes if "llama-scion" in url else cudart_bytes
        dest_file.write(payload)
        return hashlib.sha256(payload).hexdigest()

    return _downloader


class TestScionUpdater(unittest.TestCase):
    def test_alias_mapping_strict_namespace_and_determinism(self):
        self.assertEqual(updater.exe_to_alias("llama.exe"), "llama-scion")
        self.assertEqual(updater.exe_to_alias("llama-cli.exe"), "llama-scion-cli")
        self.assertEqual(updater.exe_to_alias("llama-server.exe"), "llama-scion-server")
        self.assertEqual(updater.exe_to_alias("ggml-rpc-server.exe"), "llama-scion-rpc-server")
        self.assertEqual(updater.exe_to_alias("scion-gemv-bench.exe"), "llama-scion-gemv-bench")
        self.assertEqual(updater.exe_to_alias("custom-tool.exe"), "llama-scion-custom-tool")

        entries = updater.build_bin_entries(reversed(updater.DEFAULT_BIN_EXES))
        aliases = [alias for _exe, alias in entries]
        self.assertEqual(len(entries), len(updater.DEFAULT_BIN_EXES))
        self.assertEqual(len(set(aliases)), len(aliases))
        self.assertTrue(all(alias.startswith("llama-scion") for alias in aliases))
        self.assertEqual(entries, sorted(entries, key=lambda pair: pair[0]))

    def test_reject_duplicate_aliases_and_unsafe_paths(self):
        with self.assertRaises(ValueError):
            updater.exe_to_alias("sub/llama-cli.exe")
        with self.assertRaises(ValueError):
            updater.build_bin_entries(["llama-foo.exe", "ggml-foo.exe"])

    def test_select_latest_scion_release_ignores_unrelated_and_prereleases(self):
        releases = [
            {"tag_name": "audio-cpp-v0.9.7", "draft": False, "prerelease": False, "assets": []},
            make_release(tag="scion-b12399-fffffff", draft=True),
            make_release(tag="scion-b12398-eeeeeee", prerelease=True),
            make_release(tag="scion-b12389-2089cd1"),
            make_release(tag="scion-b12397-6c727e0"),
        ]
        selected = updater.select_latest_scion_release(releases)
        self.assertEqual(selected["tag_name"], "scion-b12397-6c727e0")

    def test_create_manifest_rejects_external_url_and_missing_digest(self):
        bad_url = make_release(bin_url="https://evil.example.com/llama.zip")
        with self.assertRaises(ValueError):
            updater.create_manifest(bad_url)

        missing_digest = make_release(bin_sha=None)
        with self.assertRaises(ValueError):
            updater.create_manifest(missing_digest)

    def test_run_update_writes_and_short_circuits_idempotently(self):
        (bin_bytes, bin_sha), (cudart_bytes, cudart_sha) = make_default_archives("b12397-6c727e0")
        release = make_release("scion-b12397-6c727e0", bin_sha, cudart_sha)
        bin_url = release["assets"][0]["browser_download_url"]
        cudart_url = release["assets"][1]["browser_download_url"]

        download_count = 0

        def fake_downloader(url, dest_file):
            nonlocal download_count
            download_count += 1
            payload = bin_bytes if url == bin_url else cudart_bytes
            dest_file.write(payload)
            return hashlib.sha256(payload).hexdigest()

        with tempfile.TemporaryDirectory() as tmp:
            manifest_path = Path(tmp) / updater.TARGET_MANIFEST_NAME
            updated = updater.run_update(
                manifest_path,
                json_fetcher=lambda _url: [release],
                downloader=fake_downloader,
            )
            self.assertTrue(updated)
            self.assertEqual(download_count, 2)

            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(manifest["version"], "b12397-6c727e0")
            self.assertEqual(manifest["architecture"]["64bit"]["hash"], [bin_sha, cudart_sha])

            # Second run should short-circuit without re-downloading.
            updated_again = updater.run_update(
                manifest_path,
                json_fetcher=lambda _url: [release],
                downloader=fake_downloader,
            )
            self.assertFalse(updated_again)
            self.assertEqual(download_count, 2)

    def test_reject_downgrade_bad_sha_nested_zip_overlap_and_missing_dll(self):
        (bin_bytes, bin_sha), (cudart_bytes, cudart_sha) = make_default_archives("b12397-6c727e0")
        new_release = make_release("scion-b12397-6c727e0", bin_sha, cudart_sha)

        with tempfile.TemporaryDirectory() as tmp:
            manifest_path = Path(tmp) / updater.TARGET_MANIFEST_NAME
            updater.run_update(
                manifest_path,
                json_fetcher=lambda _url: [new_release],
                downloader=make_downloader(bin_bytes, cudart_bytes),
            )

            older_release = make_release("scion-b12389-2089cd1")
            with self.assertRaises(ValueError):
                updater.run_update(manifest_path, json_fetcher=lambda _url: [older_release])

            # Wrong manifest name blocked
            wrong_path = Path(tmp) / "other.json"
            with self.assertRaises(ValueError):
                updater.run_update(wrong_path, json_fetcher=lambda _url: [new_release])

        # Bad SHA rejected
        bad_release = make_release("scion-b12397-6c727e0", "0" * 64, cudart_sha)
        bad_manifest = updater.create_manifest(bad_release)
        with self.assertRaises(ValueError):
            updater.verify_archives(
                bad_manifest,
                downloader=make_downloader(bin_bytes, cudart_bytes),
            )

        # Nested path rejected
        nested_bin, nested_sha = build_zip_bytes({"nested/llama-cli.exe": b"x"})
        nested_manifest = updater.create_manifest(make_release("scion-b12397-6c727e0", nested_sha, cudart_sha))
        with self.assertRaises(ValueError):
            updater.verify_archives(
                nested_manifest,
                downloader=make_downloader(nested_bin, cudart_bytes),
            )

        # Overlapping file rejected
        overlap_bin, overlap_sha = make_default_archives(
            "b12397-6c727e0", extra_bin={"cudart64_13.dll": b"dup"}
        )[0]
        overlap_manifest = updater.create_manifest(
            make_release("scion-b12397-6c727e0", overlap_sha, cudart_sha)
        )
        with self.assertRaises(ValueError):
            updater.verify_archives(
                overlap_manifest,
                downloader=make_downloader(overlap_bin, cudart_bytes),
            )

        # Missing required core binary / DLL rejected
        missing_dll_bytes, missing_dll_sha = build_zip_bytes({"llama-cli.exe": b"x"})
        missing_manifest = updater.create_manifest(
            make_release("scion-b12397-6c727e0", missing_dll_sha, cudart_sha)
        )
        with self.assertRaises(ValueError):
            updater.verify_archives(
                missing_manifest,
                downloader=make_downloader(missing_dll_bytes, cudart_bytes),
            )

    def test_atomic_write_preserves_existing_manifest_on_replace_failure(self):
        (bin_bytes, bin_sha), (cudart_bytes, cudart_sha) = make_default_archives("b12397-6c727e0")
        release = make_release("scion-b12397-6c727e0", bin_sha, cudart_sha)

        with tempfile.TemporaryDirectory() as tmp:
            manifest_path = Path(tmp) / updater.TARGET_MANIFEST_NAME
            manifest_path.write_text('{"version": "b12389-2089cd1"}\n', encoding="utf-8")

            with mock.patch("os.replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    updater.run_update(
                        manifest_path,
                        json_fetcher=lambda _url: [release],
                        downloader=make_downloader(bin_bytes, cudart_bytes),
                    )
            self.assertEqual(manifest_path.read_text(encoding="utf-8"), '{"version": "b12389-2089cd1"}\n')
            leftover = list(Path(tmp).glob("llama-cpp-scion-cuda-tmp-*"))
            self.assertEqual(leftover, [])

    def test_check_update_available_and_repo_manifest_contract(self):
        r_old = make_release("scion-b12389-2089cd1")
        r_new = make_release("scion-b12397-6c727e0")
        with tempfile.TemporaryDirectory() as tmp:
            manifest_path = Path(tmp) / updater.TARGET_MANIFEST_NAME
            manifest_path.write_text('{"version": "b12389-2089cd1"}\n', encoding="utf-8")
            status = updater.check_update_available(
                manifest_path, json_fetcher=lambda _url: [r_old, r_new]
            )
            self.assertTrue(status.update_available)
            self.assertEqual(status.current_version, "b12389-2089cd1")
            self.assertEqual(status.latest_version, "b12397-6c727e0")

        repo_manifest = Path(__file__).resolve().parent.parent / "bucket" / updater.TARGET_MANIFEST_NAME
        if repo_manifest.is_file():
            data = json.loads(repo_manifest.read_text(encoding="utf-8"))
            self.assertRegex(data["version"], updater.VERSION_PATTERN)
            aliases = [entry[1] for entry in data["bin"]]
            self.assertIn("llama-scion-cli", aliases)
            self.assertIn("llama-scion-server", aliases)
            self.assertIn("llama-scion-bench", aliases)
            self.assertIn("llama-scion-quantize", aliases)
            self.assertIn("llama-scion", aliases)
            self.assertIn("llama-scion-rpc-server", aliases)
            self.assertTrue(all(a.startswith("llama-scion") for a in aliases))

    def test_toolchain_rebuild_suffix_ordering_and_legacy_cuda_fallback(self):
        self.assertTrue(updater.check_version_order("b12397-6c727e0", "b12397-6c727e0-r1"))
        self.assertTrue(updater.check_version_order("b12397-6c727e0-r1", "b12397-6c727e0-r2"))
        self.assertTrue(updater.check_version_order("b12397-6c727e0-r2", "b12398-1111111"))
        with self.assertRaises(ValueError):
            updater.check_version_order("b12397-6c727e0-r2", "b12397-6c727e0-r1")

        # Historical cuda-13.3 asset names must still resolve cleanly
        legacy_rel = make_release("scion-b12397-6c727e0", cuda_label="13.3")
        m = updater.create_manifest(legacy_rel)
        self.assertIn("cuda-13.3-x64.zip", m["architecture"]["64bit"]["url"][0])

        # Candidate toolchain rebuild (-r1) beats base release in select_latest_scion_release
        r_base = make_release("scion-b12397-6c727e0", cuda_label="13.3")
        r_rebuild = make_release("scion-b12397-6c727e0-r1", cuda_label="13")
        best = updater.select_latest_scion_release([r_base, r_rebuild])
        self.assertEqual(best["tag_name"], "scion-b12397-6c727e0-r1")


if __name__ == "__main__":
    unittest.main()
