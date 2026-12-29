"""Local OCR replay. No screenshots, player identifiers or raw OCR text are logged."""
import argparse
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
from time import perf_counter

from PIL import Image, ImageDraw, ImageFont


def synthetic(index):
    """Controlled pairs of layouts with changing numbers. Never count these as field data."""
    import os
    width, height = [(1920, 1080), (1280, 720), (2560, 1440), (3840, 2160), (3440, 1440)][index // 12 % 5]
    cycle = index // 60
    cost = [3, 4, 1][(index // 4 + cycle) % 3]
    count = (index // 4 + 3 + cycle) % 6
    double = (index // 4 + cycle // 2) % 2 == 0
    image = Image.new("RGB", (width, height), "#181b22")
    draw = ImageDraw.Draw(image)
    scale = height / 1080
    font = ImageFont.truetype(str(Path(os.environ["WINDIR"]) / "Fonts" / "msyh.ttc"), round(26 * scale))

    def point(x, y):
        return width - round((1920 - x) * scale), round(y * scale)

    def panel(x, seed):
        main = {1: [("攻击%", 18), ("生命", 2280)], 3: [("攻击%", 30), ("攻击", 100)],
                4: [("暴击", 22), ("攻击", 150)]}[cost]
        sub = [("暴击", (6.3, 7.5, 8.1, 8.7)[seed % 4]), ("暴击伤害", 15), ("重击", 7.1),
               ("攻击", 40), ("共鸣效率", 9.2)][:count]
        if not sub:
            main = [(main[0][0], round(main[0][1] * (.4 + .2 * (seed % 4)), 1)),
                    (main[1][0], round(main[1][1] * (.4 + .2 * (seed % 4))))]
        draw.text(point(x, 158), f"COST {cost}", font=font)
        for i, (name, value) in enumerate(main + sub):
            label = "重击伤害加成" if name == "重击" else name.rstrip("%")
            text = str(value) if name in ("生命", "攻击") else f"{value:.1f}%"
            draw.text(point(x, 249 + 36*i), label, font=font, anchor="lm")
            draw.text(point(x+290, 249 + 36*i), text, font=font, anchor="rm")
        draw.text(point(x, 350 + 36*count), "声骸技能", font=font)
        return {"cost": cost, "main": main, "sub": sub}

    expected = {"current": panel(1540, index + cycle)}
    if double:
        expected["left"] = panel(1160, 1)
        for y in (249, 285):
            draw.rectangle((point(1137, y-7), point(1151, y+7)), fill="white")
    return image, expected


def matches(echo, expected):
    if echo is None or expected is None:
        return echo is expected
    return echo.cost == expected["cost"] and all(
        [(r.stat_name, r.value) for r in rows] == [tuple(pair) for pair in expected[key]]
        for rows, key in ((echo.main_rows, "main"), (echo.sub_rows, "sub")))


def check(echo, label):
    if echo is None:
        return "miss" if label["current"] is not None else "correct"
    if matches(echo, label["current"]) and matches(echo.comparison_left, label.get("left")):
        return "correct"
    return "wrong"


def summary(records):
    result = dict(Counter(status for status, _ in records))
    times = sorted(t for _, t in records)
    for p in (50, 95):
        result[f"read_p{p}_ms"] = round(times[math.ceil(p * len(times) / 100) - 1], 2)
    return result


def main():
    from wuwa_score.review import CHECKING, Review, provisional, review_status
    from wuwa_score.timing import timings
    from wuwa_score.ocr import EchoReader, load_gpu_model

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gpu", action="store_true")
    parser.add_argument("--manifest", type=Path, help="Local JSONL with path, current, optional left")
    parser.add_argument("--count", type=int, default=24)
    parser.add_argument("--fast", action="store_true", help="Enable verified layout reuse")
    parser.add_argument("--verify", action="store_true", help="Run bounded rereads using the same static frame")
    parser.add_argument("--cold-layout", action="store_true", help="Drop all OCR result caches before each sample")
    args = parser.parse_args()
    if args.count < 1:
        parser.error("count must be positive")
    start = perf_counter()
    model = load_gpu_model() if args.gpu else None
    if args.gpu and model is None:
        parser.error("DirectML unavailable")
    reader = EchoReader(model)
    reader.fast_enabled = args.fast
    startup = perf_counter() - start
    records = defaultdict(list)
    previous = None
    outcomes = Counter()
    labels = [json.loads(line) for line in args.manifest.read_text(encoding="utf8").splitlines()
              if line.strip()] if args.manifest else None
    for i in range(len(labels) if labels is not None else args.count):
        if labels is not None:
            label = labels[i]
            with Image.open(args.manifest.parent / label["path"]) as source:
                image = source.convert("RGB")
        else:
            image, label = synthetic(i)
        if i == 0:
            reader.read(image, prefer_tuning=False)
            reader = EchoReader(reader.model)
            reader.fast_enabled = args.fast
        if args.cold_layout:
            reader.previous.clear()
            reader.cells.results.clear()
            reader.layouts.clear()
            reader.reset_resonator()
            previous = None
        if not i:
            timings.enabled = True
        if label.get("reset", i % 4 == 0 if labels is None else True):
            previous = None
        start = perf_counter()
        echo = reader.read(image, prefer_tuning=label.get("tuning", False), reference=previous)
        elapsed = (perf_counter() - start) * 1000
        status = check(echo, label)
        for key in ("all", str(image.size), "reference" if previous else "initial"):
            records[key].append((status, elapsed))
        if args.verify and echo:
            candidate = provisional(echo)
            if review_status(candidate):
                review = Review(candidate, image)
                tick = perf_counter()
                while review_status(candidate) == CHECKING:
                    candidate = review.step(image, reader.model)
                outcomes["reviews"] += 1
                outcomes["review_ms"] += round((perf_counter() - tick) * 1000, 2)
            outcome = "uncertain" if review_status(candidate) else check(candidate, label)
            outcomes[outcome] += 1
        elif args.verify:
            outcomes[status] += 1
        previous = echo
    print(json.dumps(dict(device="gpu" if args.gpu else "cpu", load_ms=round(startup*1000),
                          synthetic=labels is None, fast=args.fast,
                          after_review=outcomes, stages=timings.summary(), cold_layout=args.cold_layout,
                          fast_hits=reader.fast_hits, grid_hits=reader.grid_hits,
                          groups={k: summary(v) for k, v in records.items()}), indent=2))


if __name__ == "__main__":
    main()
