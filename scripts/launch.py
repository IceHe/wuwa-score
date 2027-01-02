"""Wait for the scoring window while keeping startup errors in the console."""

import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory, TemporaryFile
from time import monotonic, sleep


def launch():
    with TemporaryDirectory(prefix="wuwa-score-start-") as directory, TemporaryFile() as output:
        ready = Path(directory) / "ready"
        env = dict(os.environ, WUWA_SCORE_WINDOW_READY=str(ready), PYTHONIOENCODING="utf-8")
        child = subprocess.Popen(
            [sys.executable, "main.py"], env=env, stdin=subprocess.DEVNULL,
            stdout=output, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        deadline = monotonic() + 60
        while not ready.is_file():
            if child.poll() is not None:
                break
            if monotonic() >= deadline:
                child.terminate()
                child.wait()
                break
            sleep(.05)
        if ready.is_file():
            return 0
        output.seek(0)
        error = output.read().decode("utf-8", errors="replace")
        message = error + "\n评分窗口未能打开。请检查错误信息，重试后仍失败可通过下方链接反馈。\n"
        try:
            log = Path("cache/startup.log")
            log.parent.mkdir(exist_ok=True)
            log.write_text(message, encoding="utf-8")
        except OSError as exc:
            print(f"Cannot save startup log: {exc}", file=sys.stderr)
        sys.stderr.write(message)
        return child.returncode or 1


if __name__ == "__main__":
    sys.exit(launch())
