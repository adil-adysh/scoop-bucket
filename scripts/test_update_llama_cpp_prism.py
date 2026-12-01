#!/usr/bin/env python3
"""Offline regression tests for PrismML llama.cpp CUDA Scoop manifest updater."""

from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import update_llama_cpp_prism as updater

TAG = "prism-b12232-f702476"
VERSION = "b12232-f702476"
BIN_ZIP_NAME = f"llama-prism-{VERSION}-bin-win-cuda-13.3-x64.zip"
CUDART_ZIP_NAME = "cudart-llama-bin-win-cuda-13.3-x64.zip"


def make_zip_bytes(filenames: list[str] | tuple[str, ...]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        for name in filenames:
            zf.writestr(name, f"mock-{name}".encode("utf-8"))
    return buf.getvalue()


def make_release_fixture(
    tag: str = TAG,
    draft: bool = False,
    prerelease: bool = False,
    bin_digest: str = "sha256:" + "a" * 64,
    cudart_digest: str = "sha256:" + "b" * 64,
    include_bin: bool = True,
    include_cudart: bool = True,
    bin_url: str | None = None,
    cudart_url: str | None = None,
) -> dict:
    version = tag.removeprefix("prism-")
    bin_name = f"llama-prism-{version}-bin-win-cuda-13.3-x64.zip"
    assets = []
    if include_bin:
        assets.append(
            {
                "name": bin_name,
                "browser_download_url": bin_url
                or f"https://github.com/PrismML-Eng/llama.cpp/releases/download/{tag}/{bin_name}",
                "digest": bin_digest,
            }
        )
    if include_cudart:
        assets.append(
            {
                "name": CUDART_ZIP_NAME,
                "browser_download_url": cudart_url
                or f"https://github.com/PrismML-Eng/llama.cpp/releases/download/{tag}/{CUDART_ZIP_NAME}",
                "digest": cudart_digest,
            }
        )
    return {
        "tag_name": tag,
        "draft": draft,
        "prerelease": prerelease,
        "assets": assets,
    }


class PrismManifestTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.manifest_path = Path(self.temp_dir.name) / updater.TARGET_MANIFEST_NAME

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_paired_archives_and_metadata(self):
        manifest = updater.create_manifest(make_release_fixture())
        self.assertEqual(manifest["version"], VERSION)
        self.assertEqual(manifest["license"], "MIT")
        self.assertEqual(manifest["homepage"], "https://github.com/PrismML-Eng/llama.cpp")
        self.assertEqual(
            manifest["architecture"]["64bit"]["hash"],
            ["a" * 64, "b" * 64],
        )
        self.assertEqual(len(manifest["architecture"]["64bit"]["url"]), 2)
        self.assertIn("checkver", manifest)
        self.assertIn("autoupdate", manifest)

    def test_all_aliases_are_namespaced(self):
        manifest = updater.create_manifest(make_release_fixture())
        aliases = {exe: alias for exe, alias in manifest["bin"]}
        self.assertEqual(aliases["llama-cli.exe"], "llama-prism-cli")
        self.assertEqual(aliases["llama-server.exe"], "llama-prism-server")
        self.assertEqual(aliases["llama-bench.exe"], "llama-prism-bench")
        self.assertEqual(aliases["llama-quantize.exe"], "llama-prism-quantize")
        self.assertEqual(aliases["llama-perplexity.exe"], "llama-prism-perplexity")
        self.assertEqual(aliases["llama-imatrix.exe"], "llama-prism-imatrix")
        self.assertEqual(aliases["llama-tokenize.exe"], "llama-prism-tokenize")
        self.assertEqual(aliases["llama-embedding.exe"], "llama-prism-embedding")
        self.assertEqual(aliases["llama.exe"], "llama-prism")
        self.assertEqual(aliases["ggml-rpc-server.exe"], "llama-prism-rpc-server")
        for exe, alias in manifest["bin"]:
            self.assertTrue(alias.startswith("llama-prism"), f"Unnamespaced alias: {alias}")
            self.assertNotEqual(alias, exe[:-4], f"Alias collides with standard name: {alias}")

    def test_missing_cudart_or_bin_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "Missing release asset"):
            updater.create_manifest(make_release_fixture(include_cudart=False))
        with self.assertRaisesRegex(ValueError, "Missing release asset"):
            updater.create_manifest(make_release_fixture(include_bin=False))

    def test_bad_digest_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "Missing SHA256"):
            updater.create_manifest(make_release_fixture(bin_digest="sha256:bad"))

    def test_external_url_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "Unexpected release URL"):
            updater.create_manifest(
                make_release_fixture(bin_url="https://example.com/malicious.zip")
            )

    def test_draft_prerelease_and_bad_tag_fail_closed(self):
        with self.assertRaisesRegex(ValueError, "stable"):
            updater.create_manifest(make_release_fixture(draft=True))
        with self.assertRaisesRegex(ValueError, "stable"):
            updater.create_manifest(make_release_fixture(prerelease=True))
        for bad_tag in ("b12232-f702476", "prism-b1-abc", "v1.0.0", "prism-b12232"):
            with self.assertRaisesRegex(ValueError, "format"):
                updater.create_manifest(make_release_fixture(tag=bad_tag))

    def test_downgrade_rejected(self):
        with self.assertRaisesRegex(ValueError, "downgrade"):
            updater.check_version_order("b12232-f702476", "b12220-41c86f7")
        self.assertTrue(updater.check_version_order("b12220-41c86f7", "b12232-f702476"))
        self.assertTrue(updater.check_version_order("b9999-abcdef0", "b10000-1234567"))
        self.assertFalse(updater.check_version_order("b12232-f702476", "b12232-f702476"))

    def test_verify_archives_and_atomic_update(self):
        old_release = make_release_fixture(tag="prism-b12220-41c86f7")
        self.manifest_path.write_text(
            json.dumps(updater.create_manifest(old_release), indent=4) + "\n",
            encoding="utf-8",
        )

        bin_files = list(updater.REQUIRED_CORE_EXES) + list(updater.REQUIRED_BIN_DLLS) + ["llama-custom-tool.exe"]
        cudart_files = list(updater.REQUIRED_CUDART_DLLS)
        bin_bytes = make_zip_bytes(bin_files)
        cudart_bytes = make_zip_bytes(cudart_files)
        bin_sha = hashlib.sha256(bin_bytes).hexdigest()
        cudart_sha = hashlib.sha256(cudart_bytes).hexdigest()

        new_release = make_release_fixture(
            tag=TAG,
            bin_digest=f"sha256:{bin_sha}",
            cudart_digest=f"sha256:{cudart_sha}",
        )

        def mock_downloader(url: str, dest_file) -> str:
            payload = bin_bytes if BIN_ZIP_NAME in url else cudart_bytes
            dest_file.write(payload)
            return hashlib.sha256(payload).hexdigest()

        updated = updater.run_update(
            self.manifest_path,
            json_fetcher=lambda _url: new_release,
            downloader=mock_downloader,
        )
        self.assertTrue(updated)
        written = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(written["version"], VERSION)
        self.assertEqual(written["architecture"]["64bit"]["hash"], [bin_sha, cudart_sha])
        aliases = {exe: alias for exe, alias in written["bin"]}
        self.assertEqual(aliases["llama-custom-tool.exe"], "llama-prism-custom-tool")

        # Idempotent second run
        updated_again = updater.run_update(
            self.manifest_path,
            json_fetcher=lambda _url: new_release,
            downloader=mock_downloader,
        )
        self.assertFalse(updated_again)

    def test_verify_archives_rejects_nested_missing_and_overlapping_files(self):
        bad_bin_bytes = make_zip_bytes(["subdir/llama-cli.exe"])
        cudart_bytes = make_zip_bytes(updater.REQUIRED_CUDART_DLLS)
        release = make_release_fixture(
            bin_digest=f"sha256:{hashlib.sha256(bad_bin_bytes).hexdigest()}",
            cudart_digest=f"sha256:{hashlib.sha256(cudart_bytes).hexdigest()}",
        )
        manifest = updater.create_manifest(release)

        def dl(url: str, dest_file) -> str:
            payload = bad_bin_bytes if BIN_ZIP_NAME in url else cudart_bytes
            dest_file.write(payload)
            return hashlib.sha256(payload).hexdigest()

        with self.assertRaisesRegex(ValueError, "non-root"):
            updater.verify_archives(manifest, downloader=dl)

        # Missing DLL
        incomplete_bin = make_zip_bytes(updater.REQUIRED_CORE_EXES)
        manifest2 = updater.create_manifest(
            make_release_fixture(
                bin_digest=f"sha256:{hashlib.sha256(incomplete_bin).hexdigest()}",
                cudart_digest=f"sha256:{hashlib.sha256(cudart_bytes).hexdigest()}",
            )
        )

        def dl2(url: str, dest_file) -> str:
            payload = incomplete_bin if BIN_ZIP_NAME in url else cudart_bytes
            dest_file.write(payload)
            return hashlib.sha256(payload).hexdigest()

        with self.assertRaisesRegex(ValueError, "Missing required files"):
            updater.verify_archives(manifest2, downloader=dl2)

        # Overlapping files between archives
        overlap_bin = make_zip_bytes(
            list(updater.REQUIRED_CORE_EXES) + list(updater.REQUIRED_BIN_DLLS) + ["cudart64_13.dll"]
        )
        manifest3 = updater.create_manifest(
            make_release_fixture(
                bin_digest=f"sha256:{hashlib.sha256(overlap_bin).hexdigest()}",
                cudart_digest=f"sha256:{hashlib.sha256(cudart_bytes).hexdigest()}",
            )
        )

        def dl3(url: str, dest_file) -> str:
            payload = overlap_bin if BIN_ZIP_NAME in url else cudart_bytes
            dest_file.write(payload)
            return hashlib.sha256(payload).hexdigest()

        with self.assertRaisesRegex(ValueError, "Overlapping files"):
            updater.verify_archives(manifest3, downloader=dl3)

    def test_preservation_on_replace_failure(self):
        old_release = make_release_fixture(tag="prism-b12220-41c86f7")
        original = json.dumps(updater.create_manifest(old_release), indent=4) + "\n"
        self.manifest_path.write_text(original, encoding="utf-8")

        bin_bytes = make_zip_bytes(list(updater.REQUIRED_CORE_EXES) + list(updater.REQUIRED_BIN_DLLS))
        cudart_bytes = make_zip_bytes(updater.REQUIRED_CUDART_DLLS)
        new_release = make_release_fixture(
            tag=TAG,
            bin_digest=f"sha256:{hashlib.sha256(bin_bytes).hexdigest()}",
            cudart_digest=f"sha256:{hashlib.sha256(cudart_bytes).hexdigest()}",
        )

        def dl(url: str, dest_file) -> str:
            payload = bin_bytes if BIN_ZIP_NAME in url else cudart_bytes
            dest_file.write(payload)
            return hashlib.sha256(payload).hexdigest()

        before_files = set(os.listdir(self.temp_dir.name))
        with patch("os.replace", side_effect=OSError("disk error")):
            with self.assertRaises(OSError):
                updater.run_update(
                    self.manifest_path,
                    json_fetcher=lambda _url: new_release,
                    downloader=dl,
                )

        self.assertEqual(self.manifest_path.read_text(encoding="utf-8"), original)
        self.assertEqual(set(os.listdir(self.temp_dir.name)), before_files)

    def test_refuses_unrelated_manifest_path(self):
        other = Path(self.temp_dir.name) / "audio-cpp-cuda.json"
        other.write_text("{}", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, updater.TARGET_MANIFEST_NAME):
            updater.run_update(other)
        with self.assertRaisesRegex(ValueError, updater.TARGET_MANIFEST_NAME):
            updater.check_update_available(other)

    def test_repo_manifest_if_present_matches_contract(self):
        repo_manifest = REPO_ROOT / "bucket" / updater.TARGET_MANIFEST_NAME
        if not repo_manifest.is_file():
            return
        data = json.loads(repo_manifest.read_text(encoding="utf-8"))
        self.assertIsNotNone(re.fullmatch(updater.VERSION_PATTERN, data["version"]))
        self.assertEqual(data["license"], "MIT")
        arch = data["architecture"]["64bit"]
        self.assertEqual(len(arch["url"]), 2)
        self.assertEqual(len(arch["hash"]), 2)
        for h in arch["hash"]:
            self.assertIsNotNone(re.fullmatch(r"^[0-9a-f]{64}$", h))
        for exe, alias in data["bin"]:
            self.assertTrue(alias.startswith("llama-prism"))
            self.assertNotEqual(alias, exe[:-4])


if __name__ == "__main__":
    unittest.main()
