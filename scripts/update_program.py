"""Update the application or the local scoring templates."""

import argparse
from contextlib import contextmanager
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from zipfile import BadZipFile, ZipFile

from wuwa_score.git_support import ROOT, fetch, find_git, git_environment, install_git


REPO_URL = "https://github.com/IceHe/wuwa-score"
REPO_API = "https://api.github.com/repos/IceHe/wuwa-score"
LATEST_RELEASE = f"{REPO_API}/releases/latest"
PROGRAM_FILES = {"LICENSE.txt", "NOTICE.md", "README.md", "install.cmd", "main.py",
                 "requirements.txt", "start.cmd"}
PROGRAM_DIRS = {"docs", "scripts", "wuwa_score"}
VERSION_FILE = ".release-version"
DEPENDENCIES_PENDING = Path(".runtime") / "update-dependencies"


@contextmanager
def update_lock(root):
    import msvcrt

    cache = root / "cache"
    cache.mkdir(exist_ok=True)
    with (cache / "update.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as error:
            raise RuntimeError("已有更新正在运行。") from error
        yield


def version_key(tag):
    if not re.fullmatch(r"v\d{4}\.\d{2}\.\d{2}(?:\.\d+)?", tag):
        raise ValueError(f"无法解析发布版本号 {tag!r}。")
    components = [int(value) for value in tag[1:].split(".")]
    return (*components, 0) if len(components) == 3 else tuple(components)


def bundled_templates_available(installed):
    """Without Git, check the project's published scoring snapshot."""
    from scripts.update_xwuid_echo_templates import newer_templates

    slug = REPO_URL.removeprefix("https://github.com/")
    remote = json.loads(fetch(f"https://raw.githubusercontent.com/{slug}/main/wuwa_score/templates.json"))
    return newer_templates(json.loads(installed.read_text(encoding="utf-8")), remote)


def available_update(root, version):
    """Read remote metadata only. Match the updater's release and main channels."""
    if not (root / ".git").exists() and (root / VERSION_FILE).is_file():
        _, tag = package_source(root)
        return tag
    commit = version.split(" · ")[-1]
    if not re.fullmatch(r"[0-9a-f]{8,40}", commit):
        return None
    comparison = json.loads(fetch(f"{REPO_API}/compare/{commit}...main?per_page=1"))
    return "main" if comparison["status"] == "ahead" else None


def package_source(root):
    stamp = root / VERSION_FILE
    if not stamp.is_file():
        return f"{REPO_URL}/archive/refs/heads/main.zip", None
    installed = stamp.read_text(encoding="utf-8").strip()
    release = json.loads(fetch(LATEST_RELEASE))
    tag = release["tag_name"]
    if version_key(tag) <= version_key(installed):
        return None, None
    asset_name = f"wuwa-score-{tag}-windows-x64.zip"
    if not any(asset["name"] == asset_name for asset in release["assets"]):
        raise RuntimeError(f"GitHub Release 缺少 {asset_name}。")
    return f"{REPO_URL}/releases/download/{tag}/{asset_name}", tag


def stage_package(archive, stage):
    files = set()
    with ZipFile(archive) as bundle:
        folders = set()
        for item in bundle.infolist():
            path = PurePosixPath(item.filename)
            if (path.is_absolute() or ".." in path.parts or "\\" in item.filename
                    or ":" in item.filename):
                raise ValueError("更新压缩包包含无效路径。")
            if not path.parts:
                continue
            folders.add(path.parts[0])
            if len(path.parts) < 2 or item.is_dir():
                continue
            relative = Path(*path.parts[1:])
            if not ((len(relative.parts) == 1 and relative.name in PROGRAM_FILES)
                    or relative.parts[0] in PROGRAM_DIRS):
                continue
            if stat.S_ISLNK(item.external_attr >> 16) or relative in files:
                raise ValueError(f"更新压缩包包含重复文件或链接 {relative}。")
            destination = stage / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            with bundle.open(item) as source, destination.open("wb") as output:
                shutil.copyfileobj(source, output)
            files.add(relative)
    required = {Path("main.py"), Path("requirements.txt"), Path("scripts/install.ps1"),
                Path("scripts/run.cmd"), Path("wuwa_score/app.py"), Path("start.cmd")}
    if len(folders) != 1 or not required <= files:
        raise RuntimeError("下载的压缩包缺少程序文件。")
    return files


def mark_dependencies(root):
    marker = root / DEPENDENCIES_PENDING
    marker.parent.mkdir(exist_ok=True)
    marker.touch()


def apply_package(root, stage, backup, files):
    changed = []
    # Publish the version only after all files of that version are in place.
    for relative in sorted(files, key=lambda path: (path == Path(VERSION_FILE), path)):
        source, destination = stage / relative, root / relative
        if destination.is_symlink() or not destination.resolve().is_relative_to(root):
            raise RuntimeError(f"更新路径指向安装目录之外或是链接 {relative}。")
        if destination.exists():
            if destination.read_bytes() == source.read_bytes():
                continue
            saved = backup / relative
            saved.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(destination, saved)
        changed.append(relative)

    if any(path in changed for path in (Path("requirements.txt"), Path("scripts/install.ps1"))):
        mark_dependencies(root)
    applied = []
    try:
        for relative in changed:
            target = root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            (stage / relative).replace(target)
            applied.append(relative)
    except OSError:
        for relative in reversed(applied):
            saved = backup / relative
            if saved.exists():
                saved.replace(root / relative)
            else:
                (root / relative).unlink()
        raise
    return bool(changed)


def update_package(root):
    url, tag = package_source(root)
    if url is None:
        return False
    with tempfile.TemporaryDirectory(prefix="program-update-", dir=root / "cache") as directory:
        scratch = Path(directory)
        archive, stage = scratch / "package.zip", scratch / "stage"
        fetch(url, archive)
        files = stage_package(archive, stage)
        if tag is not None:
            (stage / VERSION_FILE).write_text(tag + "\n", encoding="utf-8")
            files.add(Path(VERSION_FILE))
        return apply_package(root, stage, scratch / "backup", files)


def update_checkout(root, git, env):
    command = [str(git), "-C", str(root)]
    before = subprocess.check_output([*command, "rev-parse", "HEAD"], env=env)
    setup_files = (root / "requirements.txt", root / "scripts/install.ps1")
    original_setup = [path.read_bytes() for path in setup_files]
    subprocess.check_output([*command, "rev-parse", "--verify", "@{upstream}"], env=env)
    try:
        subprocess.run([*command, "fetch", "--tags"], env=env, check=True, timeout=60)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        branch = subprocess.check_output([*command, "branch", "--show-current"], env=env, text=True).strip()
        remote = subprocess.check_output([*command, "config", "--get", f"branch.{branch}.remote"],
                                         env=env, text=True).strip()
        source = subprocess.check_output([*command, "remote", "get-url", remote], env=env, text=True).strip()
        alternate = subprocess.check_output([*command, "remote", "get-url", "--push", remote],
                                            env=env, text=True).strip()
        if source != f"{REPO_URL}.git" or alternate != "git@github.com:IceHe/wuwa-score.git":
            raise
        ssh_env = dict(env)
        ssh_env.setdefault("GIT_SSH_COMMAND", "ssh -oBatchMode=yes -oConnectTimeout=10")
        subprocess.run([*command, "-c", f"url.{alternate}.insteadOf={source}", "fetch", "--tags"],
                       env=ssh_env, check=True, timeout=60)
    subprocess.run([*command, "merge", "--ff-only", "@{upstream}"], env=env, check=True, timeout=60)
    after = subprocess.check_output([*command, "rev-parse", "HEAD"], env=env)
    if original_setup != [path.read_bytes() for path in setup_files]:
        mark_dependencies(root)
    return before != after


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", choices=("program", "templates"))
    parser.add_argument("--install-git", action="store_true", help="install project-local Git if needed")
    args = parser.parse_args(argv)
    with update_lock(ROOT):
        git = find_git()
        if git is None and args.install_git:
            git = install_git()
        if git is None:
            raise RuntimeError("未找到 Git。请在评分窗口同意安装 Git，或加上 --install-git。")
        env = git_environment(git)
        if args.target == "templates":
            subprocess.run([sys.executable, str(ROOT / "scripts" / "update_xwuid_echo_templates.py"),
                            "--output", str(ROOT / "cache" / "live-templates.json")],
                           env=env, cwd=ROOT, check=True, timeout=300)
            return
        changed = update_checkout(ROOT, git, env) if (ROOT / ".git").exists() else update_package(ROOT)
        print("PROGRAM_UPDATED" if changed else "PROGRAM_CURRENT")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    try:
        main()
    except (OSError, ValueError, KeyError, RuntimeError, BadZipFile, subprocess.SubprocessError) as error:
        print(f"更新失败。{error}", file=sys.stderr)
        raise SystemExit(1)
