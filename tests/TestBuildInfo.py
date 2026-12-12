from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from wuwa_score.build_info import build_label


class TestBuildInfo(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.root.joinpath(".release-version").write_text("v2026.11.28\n", encoding="utf-8")
        self.root.joinpath("wuwa_score").mkdir()

    def test_release_stamp_and_archive_commit(self):
        stamp = self.root / "wuwa_score" / "_build_commit.txt"
        stamp.write_text("1a2b3c4d" * 5 + "\n", encoding="utf-8")
        self.assertEqual(build_label(self.root), "v2026.11.28 · 1a2b3c4d")
        stamp.write_text("$Format:%H$\n", encoding="utf-8")
        self.assertEqual(build_label(self.root), "v2026.11.28 · SHA 未知")

    def test_checkout_uses_head_even_with_a_stale_release_stamp(self):
        self.root.joinpath(".git").touch()
        with (patch("wuwa_score.build_info.find_git", return_value="git"),
              patch("wuwa_score.build_info.subprocess.check_output",
                    return_value="v2026.11.26-12-g9abcdef0\n")):
            self.assertEqual(build_label(self.root), "v2026.11.26+12 · 9abcdef0")
        with patch("wuwa_score.build_info.find_git", return_value=None):
            self.assertEqual(build_label(self.root), "开发版 · SHA 未知")
