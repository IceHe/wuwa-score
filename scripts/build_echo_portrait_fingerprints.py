"""Generate compact portrait matching data from local XW-UID resource blobs."""

import argparse
from pathlib import Path
import re
import subprocess

import cv2
import numpy as np


ROOT = Path(__file__).resolve().parents[1]
AVATARS = "XutheringWavesUID/resource/avatar"


def build(resources):
    git = ["git", "-c", "gc.auto=0", "-c", "maintenance.auto=false", "-C", str(resources)]
    commit = subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip()
    listing = subprocess.check_output([*git, "ls-tree", "-r", commit, AVATARS], text=True)
    role_ids, textures, masks = [], [], []
    with subprocess.Popen([*git, "cat-file", "--batch"], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE) as blobs:
        for line in listing.splitlines():
            metadata, path = line.split("\t")
            role = re.fullmatch(r"role_head_(\d+)\.png", Path(path).name)
            if not role:
                continue
            blobs.stdin.write((metadata.split()[-1] + "\n").encode("ascii"))
            blobs.stdin.flush()
            size = int(blobs.stdout.readline().split()[-1])
            image = cv2.imdecode(np.frombuffer(blobs.stdout.read(size), np.uint8), cv2.IMREAD_UNCHANGED)
            blobs.stdout.read(1)
            if image is None or image.ndim != 3 or image.shape[2] != 4:
                raise ValueError(f"Expected a transparent portrait: {path}")
            # Keep only the opaque inner texture, with low-frequency lighting removed.
            height, width = image.shape[:2]
            inner = image[height // 4:3 * height // 4, width // 4:3 * width // 4]
            inner = cv2.resize(inner, (36, 36), interpolation=cv2.INTER_AREA)
            gray = cv2.cvtColor(inner, cv2.COLOR_BGRA2GRAY).astype(np.float32)
            texture = gray - cv2.GaussianBlur(gray, (0, 0), 2)
            mask = cv2.erode((inner[:, :, 3] > 220).astype(np.uint8), np.ones((3, 3), np.uint8))
            if mask.mean() >= 0.50:
                role_ids.append(role[1])
                textures.append(np.round(texture).clip(-127, 127).astype(np.int8) * mask.astype(np.int8))
                masks.append(mask)
        blobs.stdin.close()
        if blobs.wait() != 0 or not role_ids:
            raise RuntimeError("Failed to read portrait resources")
    output = ROOT / "wuwa_score" / "echo_portrait_fingerprints.npz"
    np.savez_compressed(output, role_ids=role_ids, textures=textures, masks=masks, commit=commit)
    print(f"{len(role_ids)} XW-UID portrait signatures from {commit}: {output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("resources", type=Path, nargs="?", default=ROOT / "cache" / "xwuid-score-resources")
    build(parser.parse_args().resources)
