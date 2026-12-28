"""Exercise the live worker on timed synthetic card switches without game access."""
import argparse
import json
import threading
from time import perf_counter

from PIL import ImageDraw

from scripts.benchmark_ocr import check, summary, synthetic
from wuwa_score.capture import GameWindow
from wuwa_score.scanner import GpuStatus, scan_live
from wuwa_score.review import review_status


class Replay:
    def __init__(self, count):
        self.count = count
        self.stop = threading.Event()
        self.index = -1
        self.started = None
        self.device = "cpu"
        self.records = []
        self.previews = self.wrong = 0
        self.advance()

    def advance(self):
        self.index += 1
        if self.index > self.count:
            self.stop.set()
            return
        # Hold a fixed 1080p client. Include changed layouts and unchanged neighbouring panels.
        self.image, self.label = synthetic(self.index % 12)
        x = 160 + self.index % 4 * 152
        ImageDraw.Draw(self.image).rectangle((x, 160, x + 120, 306), outline="#f4dd8a", width=5)
        self.game = GameWindow(1, (0, 0, *self.image.size))
        self.started = perf_counter()

    def finish(self, outcome):
        if self.index:
            self.records.append((outcome, (perf_counter() - self.started) * 1000))
        self.advance()

    def capture(self):
        if perf_counter()-self.started >= (2 if self.index else 30):
            if not self.index:
                raise TimeoutError("first selection timed out")
            self.finish("timeout")
        return None if self.stop.is_set() else (self.image, self.game)

    def put(self, event):
        if isinstance(event, GpuStatus):
            self.device = "gpu" if event.active else "cpu"
        elif event.echo is not None:
            if review_status(event.echo):
                self.previews += 1
            elif check(event.echo, self.label) == "correct":
                self.finish("correct")
            else:
                self.wrong += 1
        elif "自动重试" in event.status:
            self.stop.set()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=24)
    parser.add_argument("--gpu", action="store_true")
    args = parser.parse_args()
    if args.count < 1:
        parser.error("count must be positive")
    replay = Replay(args.count)
    preference = threading.Event()
    if args.gpu:
        preference.set()
    scan_live(replay, replay.stop, capture=replay.capture, prefer_gpu=preference if args.gpu else None)
    if len(replay.records) != args.count or (args.gpu and replay.device != "gpu"):
        parser.error("replay aborted or requested device unavailable")
    # Include timed-out windows in latency statistics to avoid hiding missed switches.
    result = {k.replace("read_", "switch_to_worker_"): v for k, v in summary(replay.records).items()}
    print(json.dumps(dict(device=replay.device, previews=replay.previews, wrong_events=replay.wrong, **result)))


if __name__ == "__main__":
    main()
