"""Offline tests of the Windows startup entry points."""
from importlib import metadata
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import check_dependencies


ROOT = Path(__file__).resolve().parents[1]


class TestStartup(unittest.TestCase):
    def test_requirements(self):
        check_dependencies.check('pip>=1\n# comment\nmissing-dependency; python_version < "2"')
        with self.assertRaises(metadata.PackageNotFoundError):
            check_dependencies.check("wuwa-score-missing-package")
        with self.assertRaises(RuntimeError):
            check_dependencies.check("pip<1")

    def test_extras_and_missing_module(self):
        dist = metadata.distribution("onnxocr-ppocrv6")

        def lookup(name):
            if name == "openvino":
                raise metadata.PackageNotFoundError(name)
            return dist if name == "onnxocr-ppocrv6" else metadata.Distribution.from_name(name)

        with patch.object(metadata, "distribution", side_effect=lookup):
            check_dependencies.check("onnxocr-ppocrv6")
            with self.assertRaises(metadata.PackageNotFoundError):
                check_dependencies.check("onnxocr-ppocrv6[openvino]")
        with patch.object(check_dependencies.util, "find_spec", return_value=None):
            with self.assertRaises(RuntimeError):
                check_dependencies.check("mss")

    @unittest.skipUnless(os.name == "nt", "Windows batch files")
    def test_bootstrap_and_repair(self):
        temp = Path(self.enterContext(TemporaryDirectory()))
        project = temp / "测试 folder"
        (project / "scripts").mkdir(parents=True)
        for filename in ("启动.cmd", "start.cmd", "scripts/run.cmd", "scripts/check_dependencies.py"):
            shutil.copyfile(ROOT / filename, project / filename)
        (project / "main.py").write_text("import sys; print(sys.argv[1]); sys.exit(7)", encoding="utf8")
        (project / "scripts/launch.py").write_text("print('window-ready')", encoding="utf8")
        # Simulate installing into this temporary project only, without downloads.
        (project / "install.cmd").write_text(
            '@echo off\necho installing\nif exist fail exit /b 1\n'
            'if not exist .venv "%TEST_PYTHON%" -m venv --without-pip .venv\n'
            'echo %TEST_SITE%> .venv\\Lib\\site-packages\\test.pth\n'
            'echo mss> requirements.txt\nexit /b 0\n', encoding="ascii")

        def run(entry, args=""):
            result = subprocess.run(f'"{os.environ["COMSPEC"]}" /d /c {entry}{args}', cwd=project,
                                    env=dict(os.environ, TEST_PYTHON=sys.executable,
                                             TEST_SITE=str(Path(sys.prefix) / "Lib/site-packages")),
                                    capture_output=True, input=b"\n", timeout=30)
            return result.returncode, result.stdout + result.stderr

        code, output = run("启动.cmd")
        self.assertEqual(code, 0, output)
        self.assertIn(b"installing", output)
        self.assertIn(b"window-ready", output)
        self.assertEqual(run("start.cmd"), (0, b"window-ready\r\n"))
        self.assertEqual(run("启动.cmd", ' "two words"'), (7, b"two words\r\n"))
        (project / "requirements.txt").write_text("wuwa-score-missing-package", encoding="ascii")
        code, output = run("start.cmd")
        self.assertEqual(code, 0, output)
        self.assertIn(b"installing", output)
        marker = project / ".runtime/update-dependencies"
        marker.parent.mkdir()
        marker.touch()
        (project / "fail").touch()
        code, output = run("启动.cmd", " --help")
        self.assertNotEqual(code, 0)
        self.assertIn(b"github.com/IceHe/wuwa-score/issues", output)
        self.assertNotIn(b"window-ready", output)
        self.assertTrue(marker.exists())
        (project / "fail").unlink()
        self.assertEqual(run("start.cmd")[0], 0)
        self.assertFalse(marker.exists())
