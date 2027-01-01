"""Identify the running build from its checkout or packaged metadata."""

import re
import subprocess

from .git_support import find_git


_RELEASE = r"v[0-9]{4}\.[0-9]{2}\.[0-9]{2}(?:\.[0-9]+)?"
_COMMIT = r"[0-9a-f]{8,64}"


def _read_stamp(path):
    try:
        return path.read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        return ""


def package_version(root):
    version = _read_stamp(root / ".release-version")
    commit = _read_stamp(root / "wuwa_score" / "_build_commit.txt")
    if not re.fullmatch(rf"{_RELEASE}(?:\+\d+)?", version):
        version = ""
    return version, commit if re.fullmatch(_COMMIT, commit) else ""


def build_label(root):
    checkout = (root / ".git").exists()
    if checkout and (git := find_git(root)):
        try:
            description = subprocess.check_output(
                [str(git), "-C", str(root), "describe", "--tags", "--always",
                 "--long", "--abbrev=8", "--match", "v[0-9]*"],
                text=True, stderr=subprocess.DEVNULL, timeout=2,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).strip()
        except (OSError, subprocess.SubprocessError):
            description = ""

        if match := re.fullmatch(rf"({_RELEASE})-([0-9]+)-g({_COMMIT})", description):
            version, distance, commit = match.groups()
            if distance != "0":
                version = f"{version}+{distance}"
            return f"{version} · {commit}"
        if re.fullmatch(_COMMIT, description):
            return f"开发版 · {description}"

    if checkout:
        return "开发版 · SHA 未知"

    version, commit = package_version(root)
    return f"{version or '开发版'} · {commit[:8] or 'SHA 未知'}"
