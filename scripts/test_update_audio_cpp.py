#!/usr/bin/env python3
"""Offline regression tests for audio.cpp release manifest generation."""
import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from update_audio_cpp import create_manifest, select_latest_stable_release

TAG = "v0.9.7"
FILES = [
    f"audio-{TAG}-bin-windows-x64-cuda13.3.zip",
    f"audio-{TAG}-cudart-windows-x64-cuda13.3.zip",
]


def fixture():
    return {
        "tag_name": TAG, "draft": False, "prerelease": False,
        "assets": [
            {
                "name": filename,
                "browser_download_url":
                    f"https://github.com/0xShug0/audio.cpp/releases/download/{TAG}/{filename}",
                "digest": "sha256:" + hexchar * 64,
            }
            for filename, hexchar in zip(FILES, ("a", "b"))
        ]
    }


class ManifestTests(unittest.TestCase):
    def test_paired_archives_and_hashes(self):
        manifest = create_manifest(fixture())
        self.assertEqual(manifest["version"], "0.9.7")
        self.assertEqual(manifest["architecture"]["64bit"]["hash"], ["a" * 64, "b" * 64])
        self.assertEqual(len(manifest["architecture"]["64bit"]["url"]), 2)
        self.assertEqual(manifest["license"], "Apache-2.0")

    def test_absent_runtime_fails_closed(self):
        data = fixture()
        data["assets"].pop()
        with self.assertRaisesRegex(ValueError, "Missing release asset"):
            create_manifest(data)

    def test_bad_digest_fails_closed(self):
        data = fixture()
        data["assets"][0]["digest"] = "sha256:bad"
        with self.assertRaisesRegex(ValueError, "Missing SHA256"):
            create_manifest(data)

    def test_external_url_fails_closed(self):
        data = fixture()
        data["assets"][0]["browser_download_url"] = "https://example.com/file.zip"
        with self.assertRaisesRegex(ValueError, "Unexpected release URL"):
            create_manifest(data)

    def test_prerelease_fails_closed(self):
        data = fixture()
        data["prerelease"] = True
        with self.assertRaisesRegex(ValueError, "stable"):
            create_manifest(data)

    def test_select_latest_stable_release_skips_suffixed_draft_and_prerelease(self):
        releases = [
            {"tag_name": "v0.9.8-mr3-acemusic", "draft": False, "prerelease": False},
            {"tag_name": "v0.9.9", "draft": True, "prerelease": False},
            {"tag_name": "v0.10.0", "draft": False, "prerelease": True},
            {"tag_name": "v0.9.7", "draft": False, "prerelease": False},
            {"tag_name": "v0.9.8", "draft": False, "prerelease": False},
        ]
        selected = select_latest_stable_release(releases)
        self.assertEqual(selected["tag_name"], "v0.9.8")

    def test_select_latest_stable_release_fails_when_none_stable(self):
        releases = [
            {"tag_name": "v0.9.8-mr3-acemusic", "draft": False, "prerelease": False},
            {"tag_name": "v0.9.9", "draft": True, "prerelease": False},
        ]
        with self.assertRaisesRegex(ValueError, "No stable vX.Y.Z release found"):
            select_latest_stable_release(releases)


if __name__ == "__main__":
    unittest.main()
