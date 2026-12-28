"""Opt-in, bounded OCR timing samples. No pixels, OCR text or player identifiers."""
from collections import defaultdict, deque
import json
import logging
from math import ceil
import os
from pathlib import Path
from threading import Lock
from time import perf_counter


class Timings:
    def __init__(self):
        self.enabled = os.environ.get("WUWA_OCR_TIMINGS") == "1"
        self.samples = defaultdict(lambda: deque(maxlen=2048))
        self.lock = Lock()

    def start(self):
        return perf_counter() if self.enabled else None

    def end(self, name, started):
        if started is not None:
            elapsed = (perf_counter() - started) * 1000
            with self.lock:
                self.samples[name].append(elapsed)

    def summary(self):
        result = {}
        with self.lock:
            for name, samples in self.samples.items():
                values = sorted(samples)
                result[name] = {"n": len(values), **{
                    f"p{p}_ms": round(values[ceil(len(values)*p/100)-1], 2) for p in (50, 95)}}
        return result

    def save(self):
        if not self.enabled:
            return
        path = Path(__file__).resolve().parents[1] / "cache" / "ocr-timings.json"
        try:
            path.parent.mkdir(exist_ok=True)
            path.write_text(json.dumps(self.summary(), indent=2), encoding="utf8")
        except OSError:
            logging.exception("Could not save OCR timings")


timings = Timings()
