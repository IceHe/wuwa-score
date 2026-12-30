"""Clock-driven replay of labelled animation through the production scanner."""
import argparse
from bisect import bisect_right
from collections import Counter
import json
import math
from pathlib import Path
import threading
from time import perf_counter

from PIL import Image, ImageDraw

from scripts.benchmark_ocr import check, synthetic
from wuwa_score.capture import GameWindow
from wuwa_score.scanner import GpuStatus, scan_live


def stress(count, rotation=0, *, cold=False):
    # Pre-render before starting the clock. Neither capture nor put advances
    # the scene. Each transition covers the panel for its first 80 ms.
    frames, cases = [], []
    start = 0
    for i in range(0 if cold else -1, count):
        image, label = synthetic(i % 12)
        draw = ImageDraw.Draw(image)
        x = 160 + i % 4 * 152
        draw.rectangle((x, 160, x + 120, 306), outline="#f4dd8a", width=5)
        hidden = image.copy()
        ImageDraw.Draw(hidden).rectangle((1080, 135, 1919, 580), fill="#181b22")
        frames.append((start, hidden))
        hold = 3000 if i < 0 else (1200, 600, 300)[(i + rotation) % 3]
        ready = start + 80
        cases.append(dict(start=start, ready=ready, group="warmup" if i < 0 else str(hold), **label))
        phases = []
        for phase in range(4):
            # Animated edges in the model area plus light varying behind text.
            moving = image.copy()
            paint = ImageDraw.Draw(moving)
            edge = 1110 + phase * 14 if "left" not in label else 975 + phase * 14
            paint.rectangle((edge - 110, 177, edge + 90, 390), fill="#ccc8c2")
            paint.line((edge, 177, edge + 16, 390), fill="white", width=7)
            box = (1530, 225, 1850, 493)
            patch = moving.crop(box)
            patch = patch.point([min(255, n + phase * 4) if n < 110 else n for n in range(256)] * 3)
            moving.paste(patch, box)
            phases.append(moving)
        # Cycle through four pre-rendered phases on a 60 Hz timeline.
        cycle = (0, 1, 2, 3, 2, 1)
        for tick in range(hold * 60 // 1000):
            frames.append((ready + tick * 1000 / 60, phases[cycle[tick % len(cycle)]]))
        start = ready + hold
    return frames, cases, start


def recording(path):
    data = json.loads(path.read_text(encoding="utf8"))
    frames = []
    for ts, name in data["frames"]:
        with Image.open(path.parent / name) as image:
            frames.append((ts, image.convert("RGB")))
    return frames, data["cases"], data["end"]


def classify(event, label):
    echo = event.echo
    if echo is None:
        return "blank"
    partial = getattr(echo, "review", "") or getattr(echo.comparison_left, "review", "")
    if echo.comparison_pending:
        return "incomplete"
    if check(echo, label) != "correct":
        return "bad_preview" if partial else "wrong"
    return "preview" if partial else "correct"


def summarize(cases, end, events, *, details=None):
    # Track both publication and the state retained between messages. A late
    # answer is never credited to a card that has already disappeared.
    rows = []
    for case, following in zip(cases, cases[1:] + [{"start": end}]):
        start, ready, finish = case["start"], case["ready"], following["start"]
        row = Counter()
        row["window_ms"] = finish - ready
        current = None
        last = ready
        first = confirmed = None
        for ts, event in events:
            if ts >= finish:
                break
            if ts >= ready:
                if current is not None:
                    row[current + "_ms"] += ts - last
                last = ts
            if event.echo is not None or event.clear:
                current = classify(event, case)
            if ts < start:
                continue
            if event.analyzing:
                row["analyzing"] += 1
            if ts < ready:
                if event.echo is not None:
                    row["transition_outputs"] += 1
                continue
            if event.echo is not None:
                row[current + "_events"] += 1
                if current in ("correct", "preview") and first is None:
                    first = ts - ready
                if current == "correct" and confirmed is None:
                    confirmed = ts - ready
        if current is not None:
            row[current + "_ms"] += finish - last
        rows.append(dict(group=case["group"], first=first, confirmed=confirmed, **row))

    if details is not None:
        details.extend(dict(index=i, ready=case["ready"], **row)
                       for i, (case, row) in enumerate(zip(cases, rows)))

    def group(items):
        def latency(key):
            times = sorted(x[key] for x in items if x[key] is not None)
            return dict(missed=len(items)-len(times), within200=sum(t <= 200 for t in times),
                        within400=sum(t <= 400 for t in times),
                        **{f"success_p{p}_ms": round(times[math.ceil(len(times)*p/100)-1], 1) if times else None
                           for p in (50, 95)})

        def total(key):
            return sum(x.get(key, 0) for x in items)

        return dict(n=len(items), first=latency("first"), confirmed=latency("confirmed"),
                    confirmed_coverage_pct=round(total("correct_ms") / total("window_ms") * 100, 2),
                    wrong_or_stale_ms=round(total("wrong_ms")), wrong_events=total("wrong_events"),
                    incorrect_previews=total("bad_preview_events"), analyzing=total("analyzing"),
                    transition_outputs=total("transition_outputs"))

    return {key: group([x for x in rows if x["group"] == key])
            for key in dict.fromkeys(x["group"] for x in rows)}


class Replay:
    def __init__(self, frames, cases, end):
        self.times, self.images = zip(*frames)
        self.cases, self.end = cases, end
        if (not cases or cases[0]["start"] != 0 or self.times[0] != 0 or self.times[-1] >= end
                or any(a >= b for a, b in zip(self.times, self.times[1:]))
                or any(not a["start"] <= a["ready"] < b["start"]
                       for a, b in zip(cases, cases[1:] + [{"start": end}]))
                or len({im.size for im in self.images}) != 1):
            raise ValueError("Invalid timestamps or inconsistent client size")
        self.game = GameWindow(1, (0, 0, *self.images[0].size))
        self.events = []
        self.seen = set()
        self.stop = threading.Event()
        self.origin = None
        self.calls = 0
        self.gpu = False

    def capture(self):
        self.calls += 1
        # The scanner discards its initial capture while loading the model.
        if self.calls == 1:
            return self.images[0], self.game
        if self.origin is None:
            self.origin = perf_counter()
        elapsed = (perf_counter() - self.origin) * 1000
        if elapsed >= self.end:
            self.stop.set()
            return None
        index = bisect_right(self.times, elapsed) - 1
        self.seen.add(index)
        return self.images[index], self.game

    def put(self, event):
        if isinstance(event, GpuStatus):
            self.gpu = event.active
        elif "自动重试" in event.status:
            raise RuntimeError(event.status)
        elif self.origin is not None:
            self.events.append(((perf_counter() - self.origin) * 1000, event))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--count", type=int, default=12)
    parser.add_argument("--gpu", action="store_true")
    parser.add_argument("--cold", action="store_true", help="No synthetic warmup window")
    parser.add_argument("--rotation", type=int, choices=range(3), default=0)
    parser.add_argument("--detect", action="store_true", help="Force detector fallback for changed panels")
    parser.add_argument("--trace", action="store_true", help="Record per-case and per-read timings")
    parser.add_argument("--contention", action="store_true", help="Run controlled GPU workload on a single NVIDIA GPU")
    args = parser.parse_args()
    if not 1 <= args.count <= 24:
        parser.error("count must be 1–24 per run")
    if args.contention and not args.gpu:
        parser.error("--contention requires --gpu")
    if args.manifest and (args.rotation or args.cold):
        parser.error("--rotation and --cold are only for the synthetic timeline")
    replay = Replay(*(recording(args.manifest) if args.manifest else stress(args.count, args.rotation, cold=args.cold)))
    device = threading.Event()
    if args.gpu:
        device.set()
    from contextlib import ExitStack
    extra = {}
    with ExitStack() as stack:
        if args.detect:
            from unittest.mock import patch
            from wuwa_score import layout
            stack.enter_context(patch.object(layout, "reuse", return_value=None))
            stack.enter_context(patch.object(layout, "read_grid", return_value=None))
        if args.trace:
            from scripts.replay_trace import instrument
            extra["reads"] = stack.enter_context(instrument(replay))
        if args.contention:
            from scripts.gpu_contention import contention
            extra["load"] = stack.enter_context(contention())
        start = perf_counter()
        scan_live(replay, replay.stop, capture=replay.capture, prefer_gpu=device if args.gpu else None)
    if args.gpu != replay.gpu:
        parser.error("device unavailable")
    details = extra.setdefault("cases", []) if args.trace else None
    groups = summarize(replay.cases, replay.end, replay.events, details=details)
    print(json.dumps(dict(device="gpu" if replay.gpu else "cpu",
                          startup_ms=round((replay.origin-start)*1000),
                          frames=len(replay.images), sampled=len(replay.seen),
                          groups=groups, rotation=args.rotation, cold=args.cold, detect=args.detect, **extra)))


if __name__ == "__main__":
    main()
