"""Locate Git or install a verified, project-local Git for Windows."""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from urllib.request import Request, urlopen
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
GIT_VERSION = "2.56.1"
GIT_URL = ("https://github.com/git-for-windows/git/releases/download/"
           f"v{GIT_VERSION}.windows.1/MinGit-{GIT_VERSION}-64-bit.zip")
GIT_SHA256 = "4a92850b6e917da4fd010669b614b55dccf5b0ec333a534cc4be4700dfefdafd"


def find_git(root=ROOT):
    command = shutil.which("git")
    if command:
        return Path(command).resolve()
    candidates = [root / ".runtime" / f"git-{GIT_VERSION}" / "cmd" / "git.exe"]
    for variable in ("ProgramW6432", "ProgramFiles", "LOCALAPPDATA"):
        if directory := os.environ.get(variable):
            base = Path(directory) / "Programs" if variable == "LOCALAPPDATA" else Path(directory)
            candidates.append(base / "Git" / "cmd" / "git.exe")
    return next((path for path in candidates if path.is_file()), None)


def fetch(url, destination=None):
    system = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32"
    powershell = system / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    if destination is not None and powershell.is_file():
        command = (
            "$ErrorActionPreference = 'Stop'\n"
            "$ProgressPreference = 'SilentlyContinue'\n"
            "[Net.ServicePointManager]::SecurityProtocol = "
            "[Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12\n"
            "Invoke-WebRequest -UseBasicParsing -TimeoutSec 90 "
            "-Uri $env:WUWA_SCORE_DOWNLOAD_URL -OutFile $env:WUWA_SCORE_DOWNLOAD_PATH"
        )
        env = {**os.environ, "WUWA_SCORE_DOWNLOAD_URL": url, "WUWA_SCORE_DOWNLOAD_PATH": str(destination)}
        subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-Command", command],
                       env=env, check=True, timeout=120)
        return None
    curl = system / "curl.exe"
    if destination is None and curl.is_file():
        command = [str(curl), "--fail", "--silent", "--show-error", "--location",
                   "--retry", "2", "--connect-timeout", "12", "--max-time", "90",
                   "--user-agent", "wuwa-score-updater"]
        return subprocess.check_output([*command, url], timeout=120)
    with urlopen(Request(url, headers={"User-Agent": "wuwa-score-updater"}), timeout=60) as response:
        if destination is None:
            return response.read()
        with destination.open("wb") as output:
            shutil.copyfileobj(response, output)
    return None


def install_git(root=ROOT):
    if executable := find_git(root):
        return executable
    runtime = root / ".runtime"
    runtime.mkdir(parents=True, exist_ok=True)
    target = runtime / f"git-{GIT_VERSION}"
    executable = target / "cmd" / "git.exe"
    with tempfile.TemporaryDirectory(prefix="install-git-", dir=runtime) as scratch:
        scratch = Path(scratch)
        archive = scratch / "mingit.zip"
        print(f"Downloading Git for Windows {GIT_VERSION}…", flush=True)
        fetch(GIT_URL, archive)
        with archive.open("rb") as source:
            if hashlib.file_digest(source, "sha256").hexdigest() != GIT_SHA256:
                raise RuntimeError("Git 下载文件的 SHA-256 校验失败。")
        staged = scratch / "git"
        with ZipFile(archive) as bundle:
            bundle.extractall(staged)
        subprocess.run([str(staged / "cmd" / "git.exe"), "--version"], check=True)
        try:
            staged.rename(target)
        except FileExistsError:
            if not executable.is_file():
                raise
    return executable


def git_environment(executable):
    return {**os.environ, "PATH": str(executable.parent) + os.pathsep + os.environ.get("PATH", ""),
            "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "PYTHONUTF8": "1"}
