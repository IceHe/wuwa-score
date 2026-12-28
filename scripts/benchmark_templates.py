"""Offline shadow evaluation of icon or number templates. Never writes live OCR state."""
import argparse
from collections import Counter
import json
from pathlib import Path
from time import perf_counter

import cv2
import numpy as np
from PIL import Image


def feature(image, kind):
    # The classifier never infers a percentage sign from an attribute icon.
    width = 32 if kind == "icon" else 96
    gray = np.asarray(image.convert("L"))
    if gray.std() < 6:
        return None
    gray = cv2.resize(gray, (width, 32), interpolation=cv2.INTER_AREA).astype(np.float32)
    gray -= gray.mean()
    length = np.linalg.norm(gray)
    return gray / length if length else None


def classify(bank, image, kind, threshold=.90, margin=.08):
    query = feature(image, kind)
    if query is None:
        return None
    scores = {}
    for name, template in bank:
        score = float(np.sum(template * query))
        scores[name] = max(scores.get(name, -1.), score)
    ranked = sorted(scores, key=scores.get, reverse=True)
    if len(ranked) < 2 or scores[ranked[0]] < threshold or scores[ranked[0]] - scores[ranked[1]] < margin:
        return None
    return ranked[0]


def evaluate(manifest, kind):
    rows = [json.loads(line) for line in manifest.read_text(encoding="utf8").splitlines() if line.strip()]
    groups = {split: [row for row in rows if row["split"] == split] for split in ("train", "test")}
    if not all(groups.values()) or sum(map(len, groups.values())) != len(rows):
        raise ValueError("provide train and test rows")
    for field in ("session", "path"):
        if {r[field] for r in groups["train"]} & {r[field] for r in groups["test"]}:
            raise ValueError("train and test must have separate sessions and images")

    def load(row):
        with Image.open(manifest.parent / row["path"]) as im:
            return im.crop(tuple(row["box"])) if "box" in row else im.copy()

    bank = []
    for row in groups["train"]:
        vector = feature(load(row), kind)
        if vector is not None:
            bank.append((row["label"], vector))
    counts = Counter()
    elapsed = []
    for row in groups["test"]:
        image = load(row)
        start = perf_counter()
        label = classify(bank, image, kind)
        elapsed.append((perf_counter() - start) * 1000)
        counts["rejected" if label is None else "correct" if label == row["label"] else "wrong"] += 1
    return dict(counts, coverage=1-counts["rejected"]/len(elapsed), templates=len(bank),
                p50_ms=float(np.median(elapsed)), p95_ms=float(np.percentile(elapsed, 95)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--kind", choices=["icon", "number"], default="icon")
    args = parser.parse_args()
    print(json.dumps(evaluate(args.manifest, args.kind), indent=2))
