import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from scripts import update_program


class TestProgramUpdate(unittest.TestCase):
    def test_startup_notice_follows_installed_channel(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.object(update_program, "fetch", return_value=b'{"status":"ahead"}') as fetch:
                self.assertEqual(update_program.available_update(root, "开发版 · 1234abcd"), "main")
                self.assertIn("/compare/1234abcd...main", fetch.call_args.args[0])
                fetch.return_value = b'{"status":"behind"}'
                self.assertIsNone(update_program.available_update(root, "开发版 · 1234abcd"))
            (root / update_program.VERSION_FILE).write_text("v2026.12.28")
            with patch.object(update_program, "package_source", return_value=("url", "v2027.01.01")):
                self.assertEqual(update_program.available_update(root, "开发版"), "v2027.01.01")

    def test_checkout_fetches_release_tags_even_when_head_is_current(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "scripts").mkdir()
            (root / "scripts/install.ps1").touch()
            (root / "requirements.txt").touch()
            with (patch.object(update_program.subprocess, "check_output", return_value=b"head"),
                  patch.object(update_program.subprocess, "run") as run):
                self.assertFalse(update_program.update_checkout(root, "git", {}))
                self.assertEqual(run.call_args_list[0].args[0][-2:], ["fetch", "--tags"])

    def test_release_package_updates_program_and_preserves_local_data(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            cache = root / "cache"
            cache.mkdir()
            (cache / "live-templates.json").write_bytes(b"local weights")
            (root / ".release-version").write_bytes(b"v2026.11.28")
            (root / "requirements.txt").write_bytes(b"old")
            tag = "v2026.11.28.1"
            name = f"wuwa-score-{tag}-windows-x64"

            def fetch(url, destination=None):
                if url == update_program.LATEST_RELEASE:
                    return json.dumps({"tag_name": tag, "assets": [{"name": name + ".zip"}]}).encode()
                self.assertTrue(url.endswith(f"/{tag}/{name}.zip"))
                with ZipFile(destination, "w") as archive:
                    for path in ("main.py", "requirements.txt", "scripts/install.ps1",
                                 "scripts/run.cmd", "wuwa_score/app.py", "start.cmd",
                                 "cache/live-templates.json", ".runtime/python.exe"):
                        archive.writestr(f"{name}/{path}", b"updated")

            with patch.object(update_program, "fetch", side_effect=fetch):
                self.assertTrue(update_program.update_package(root))
                self.assertFalse(update_program.update_package(root))

            self.assertEqual((root / "requirements.txt").read_bytes(), b"updated")
            self.assertEqual((root / ".release-version").read_text().strip(), tag)
            self.assertTrue((root / update_program.DEPENDENCIES_PENDING).is_file())
            self.assertFalse((root / ".runtime/python.exe").exists())
            self.assertEqual((cache / "live-templates.json").read_bytes(), b"local weights")

    def test_archive_cannot_install_above_its_root(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bundle = root / "package.zip"
            with ZipFile(bundle, "w") as archive:
                archive.writestr("package/../outside.py", "")
            with self.assertRaises(ValueError):
                update_program.stage_package(bundle, root / "stage")
            self.assertFalse((root / "outside.py").exists())
