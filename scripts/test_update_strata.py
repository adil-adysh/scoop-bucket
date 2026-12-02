#!/usr/bin/env python3
"""Offline regression tests for Strata Control CLI Scoop manifest updater."""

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

import update_strata as updater

TAG = "v0.2.24"
VERSION = "0.2.24"
CONTROL_VERSION = "0.1.72"
CONTROL_ZIP_NAME = f"strata-control-{CONTROL_VERSION}-windows-x86_64.zip"


def make_control_zip_bytes(
    control_version: str = CONTROL_VERSION,
    include_handover_guard: bool = True,
    include_no_control_flag: bool = True,
    extra_entries: dict[str, bytes] | None = None,
    omit: set[str] | None = None,
) -> bytes:
    omit = omit or set()
    files: dict[str, bytes] = {
        "bin/strata.cmd": b"@echo off\r\n",
        "bin/strata-direct.ps1": b"# Strata Terminal launcher for PowerShell\n",
        "strata.py": b"print('strata')\n",
        "VERSION": (control_version + "\n").encode("utf-8"),
        "BUNDLE.json": json.dumps(
            {
                "schema_version": 1,
                "component": "strata-control",
                "version": control_version,
                "target": "windows-x86_64",
            }
        ).encode("utf-8"),
        "python/python.exe": b"MZmock",
        "strata_cli/cli.py": b"def main(): return 0\n",
        "strata_cli/handover.py": (
            b'ENV_OFF = "STRATA_NO_HANDOVER"\n' if include_handover_guard else b"# removed\n"
        ),
        "strata_cli/update_cmd.py": (
            b'update.add_argument("--no-control")\n' if include_no_control_flag else b"# removed\n"
        ),
        "strata_control/engine_component.py": b"COMPONENT_ID = 'strata-engine'\n",
    }
    if extra_entries:
        files.update(extra_entries)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        for name, content in files.items():
            if name not in omit:
                zf.writestr(name, content)
    return buf.getvalue()


def make_release_fixture(
    tag: str = TAG,
    control_version: str = CONTROL_VERSION,
    draft: bool = False,
    prerelease: bool = False,
    zip_sha: str = "a" * 64,
    zip_size: int = 62688052,
    include_control: bool = True,
    include_install_manifest: bool = True,
    include_sha256sums: bool = True,
    include_feed: bool = True,
    control_url: str | None = None,
) -> tuple[dict, dict[str, str]]:
    ctrl_name = f"strata-control-{control_version}-windows-x86_64.zip"
    base_url = f"https://github.com/Niko1221/Strata/releases/download/{tag}"
    assets = []
    if include_control:
        assets.append(
            {
                "name": ctrl_name,
                "browser_download_url": control_url or f"{base_url}/{ctrl_name}",
                "digest": f"sha256:{zip_sha}",
                "size": zip_size,
            }
        )
    if include_install_manifest:
        assets.append(
            {
                "name": "install-manifest.txt",
                "browser_download_url": f"{base_url}/install-manifest.txt",
                "digest": "sha256:" + "c" * 64,
                "size": 500,
            }
        )
    if include_sha256sums:
        assets.append(
            {
                "name": "SHA256SUMS.txt",
                "browser_download_url": f"{base_url}/SHA256SUMS.txt",
                "digest": "sha256:" + "d" * 64,
                "size": 1000,
            }
        )
    if include_feed:
        assets.extend(
            [
                {
                    "name": "strata-feed.json",
                    "browser_download_url": f"{base_url}/strata-feed.json",
                    "digest": "sha256:" + "e" * 64,
                    "size": 30000,
                },
                {
                    "name": "strata-feed.json.sig",
                    "browser_download_url": f"{base_url}/strata-feed.json.sig",
                    "digest": "sha256:" + "f" * 64,
                    "size": 151,
                },
            ]
        )

    texts = {
        f"{base_url}/install-manifest.txt": (
            f"linux-x86_64 {control_version} strata-control-{control_version}-linux-x86_64.tar.gz {'b'*64} 90000000\n"
            f"windows-x86_64 {control_version} {ctrl_name} {zip_sha} {zip_size}\n"
        ),
        f"{base_url}/SHA256SUMS.txt": (
            f"{zip_sha}  {ctrl_name}\n"
            f"{'e'*64}  strata-feed.json\n"
        ),
    }
    release = {
        "tag_name": tag,
        "draft": draft,
        "prerelease": prerelease,
        "assets": assets,
    }
    return release, texts


class StrataManifestTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.manifest_path = Path(self.temp_dir.name) / updater.TARGET_MANIFEST_NAME

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_valid_manifest_and_shim_contract(self):
        release, texts = make_release_fixture()
        manifest = updater.create_manifest(release, text_fetcher=texts.__getitem__)
        self.assertEqual(manifest["version"], VERSION)
        self.assertEqual(manifest["license"], "MIT")
        self.assertEqual(manifest["homepage"], "https://github.com/Niko1221/Strata")
        self.assertEqual(manifest["architecture"]["64bit"]["hash"], "a" * 64)
        self.assertEqual(manifest["bin"], [["bin\\strata-scoop.cmd", "strata"]])
        self.assertIn("pre_install", manifest)
        self.assertIn("STRATA_NO_HANDOVER=1", "\n".join(manifest["pre_install"]))
        self.assertIn("--no-control", "\n".join(manifest["pre_install"]))

    def test_missing_assets_fail_closed(self):
        for kw in (
            {"include_control": False},
            {"include_install_manifest": False},
            {"include_sha256sums": False},
            {"include_feed": False},
        ):
            release, texts = make_release_fixture(**kw)
            with self.assertRaises(ValueError):
                updater.create_manifest(release, text_fetcher=texts.__getitem__)

    def test_checksum_and_manifest_mismatches_fail_closed(self):
        release, texts = make_release_fixture()
        bad_url = f"https://github.com/Niko1221/Strata/releases/download/{TAG}/SHA256SUMS.txt"
        texts[bad_url] = f"{'0'*64}  {CONTROL_ZIP_NAME}\n"
        with self.assertRaisesRegex(ValueError, "SHA256SUMS.txt mismatch"):
            updater.create_manifest(release, text_fetcher=texts.__getitem__)

        release2, texts2 = make_release_fixture()
        im_url = f"https://github.com/Niko1221/Strata/releases/download/{TAG}/install-manifest.txt"
        texts2[im_url] = f"windows-x86_64 {CONTROL_VERSION} {CONTROL_ZIP_NAME} {'0'*64} 62688052\n"
        with self.assertRaisesRegex(ValueError, "install-manifest.txt mismatch"):
            updater.create_manifest(release2, text_fetcher=texts2.__getitem__)

    def test_external_url_and_draft_prerelease_fail_closed(self):
        release, texts = make_release_fixture(
            control_url="https://example.com/malicious.zip"
        )
        with self.assertRaisesRegex(ValueError, "Unexpected release URL"):
            updater.create_manifest(release, text_fetcher=texts.__getitem__)

        for kw in ({"draft": True}, {"prerelease": True}, {"tag": "v0.2.24-rc1"}):
            rel, txt = make_release_fixture(**kw)
            with self.assertRaises(ValueError):
                updater.create_manifest(rel, text_fetcher=txt.__getitem__)

    def test_downgrade_rejected(self):
        with self.assertRaisesRegex(ValueError, "downgrade"):
            updater.check_version_order("0.2.24", "0.2.23")
        self.assertTrue(updater.check_version_order("0.2.23", "0.2.24"))
        self.assertTrue(updater.check_version_order("0.2.9", "0.2.10"))
        self.assertFalse(updater.check_version_order("0.2.24", "0.2.24"))

    def test_verify_archive_and_atomic_update(self):
        old_zip = make_control_zip_bytes(control_version="0.1.70")
        old_sha = hashlib.sha256(old_zip).hexdigest()
        old_rel, old_txt = make_release_fixture(
            tag="v0.2.23",
            control_version="0.1.70",
            zip_sha=old_sha,
            zip_size=len(old_zip),
        )
        self.manifest_path.write_text(
            json.dumps(
                updater.create_manifest(old_rel, text_fetcher=old_txt.__getitem__),
                indent=4,
            )
            + "\n",
            encoding="utf-8",
        )

        new_zip = make_control_zip_bytes(control_version=CONTROL_VERSION)
        new_sha = hashlib.sha256(new_zip).hexdigest()
        new_rel, new_txt = make_release_fixture(
            tag=TAG,
            control_version=CONTROL_VERSION,
            zip_sha=new_sha,
            zip_size=len(new_zip),
        )

        def mock_dl(url: str, dest_file) -> str:
            dest_file.write(new_zip)
            return hashlib.sha256(new_zip).hexdigest()

        updated = updater.run_update(
            self.manifest_path,
            json_fetcher=lambda _url: new_rel,
            text_fetcher=new_txt.__getitem__,
            downloader=mock_dl,
        )
        self.assertTrue(updated)
        written = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(written["version"], VERSION)
        self.assertEqual(written["architecture"]["64bit"]["hash"], new_sha)

        # Idempotent second run
        updated_again = updater.run_update(
            self.manifest_path,
            json_fetcher=lambda _url: new_rel,
            text_fetcher=new_txt.__getitem__,
            downloader=mock_dl,
        )
        self.assertFalse(updated_again)

    def test_verify_archive_rejects_bad_layout_and_protocol_drift(self):
        # Missing required file
        bad1 = make_control_zip_bytes(omit={"bin/strata.cmd"})
        rel1, txt1 = make_release_fixture(zip_sha=hashlib.sha256(bad1).hexdigest(), zip_size=len(bad1))
        m1 = updater.create_manifest(rel1, text_fetcher=txt1.__getitem__)
        with self.assertRaisesRegex(ValueError, "Missing required files"):
            updater.verify_archive(m1, downloader=lambda _u, f: (f.write(bad1), hashlib.sha256(bad1).hexdigest())[1])

        # Path traversal
        bad2 = make_control_zip_bytes(extra_entries={"../evil.txt": b"x"})
        rel2, txt2 = make_release_fixture(zip_sha=hashlib.sha256(bad2).hexdigest(), zip_size=len(bad2))
        m2 = updater.create_manifest(rel2, text_fetcher=txt2.__getitem__)
        with self.assertRaisesRegex(ValueError, "path traversal"):
            updater.verify_archive(m2, downloader=lambda _u, f: (f.write(bad2), hashlib.sha256(bad2).hexdigest())[1])

        # Protocol drift: STRATA_NO_HANDOVER removed
        bad3 = make_control_zip_bytes(include_handover_guard=False)
        rel3, txt3 = make_release_fixture(zip_sha=hashlib.sha256(bad3).hexdigest(), zip_size=len(bad3))
        m3 = updater.create_manifest(rel3, text_fetcher=txt3.__getitem__)
        with self.assertRaisesRegex(ValueError, "STRATA_NO_HANDOVER"):
            updater.verify_archive(m3, downloader=lambda _u, f: (f.write(bad3), hashlib.sha256(bad3).hexdigest())[1])

        # Protocol drift: --no-control removed
        bad4 = make_control_zip_bytes(include_no_control_flag=False)
        rel4, txt4 = make_release_fixture(zip_sha=hashlib.sha256(bad4).hexdigest(), zip_size=len(bad4))
        m4 = updater.create_manifest(rel4, text_fetcher=txt4.__getitem__)
        with self.assertRaisesRegex(ValueError, "--no-control"):
            updater.verify_archive(m4, downloader=lambda _u, f: (f.write(bad4), hashlib.sha256(bad4).hexdigest())[1])

    def test_preservation_on_replace_failure(self):
        old_rel, old_txt = make_release_fixture(tag="v0.2.23", control_version="0.1.70")
        original = json.dumps(updater.create_manifest(old_rel, text_fetcher=old_txt.__getitem__), indent=4) + "\n"
        self.manifest_path.write_text(original, encoding="utf-8")

        new_zip = make_control_zip_bytes()
        new_rel, new_txt = make_release_fixture(
            zip_sha=hashlib.sha256(new_zip).hexdigest(), zip_size=len(new_zip)
        )

        before_files = set(os.listdir(self.temp_dir.name))
        with patch("os.replace", side_effect=OSError("disk error")):
            with self.assertRaises(OSError):
                updater.run_update(
                    self.manifest_path,
                    json_fetcher=lambda _url: new_rel,
                    text_fetcher=new_txt.__getitem__,
                    downloader=lambda _u, f: (f.write(new_zip), hashlib.sha256(new_zip).hexdigest())[1],
                )

        self.assertEqual(self.manifest_path.read_text(encoding="utf-8"), original)
        self.assertEqual(set(os.listdir(self.temp_dir.name)), before_files)

    def test_refuses_unrelated_manifest_path(self):
        other = Path(self.temp_dir.name) / "git-explain.json"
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
        self.assertIsNotNone(re.fullmatch(r"^[0-9a-f]{64}$", arch["hash"]))
        self.assertEqual(data["bin"], [["bin\\strata-scoop.cmd", "strata"]])
        for _target, alias in data["bin"]:
            self.assertTrue(alias.startswith("strata"))
            self.assertFalse(alias.startswith("llama"))


if __name__ == "__main__":
    unittest.main()
