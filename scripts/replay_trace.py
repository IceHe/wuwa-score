"""Benchmark-only timing hooks. Do not keep screen contents or recognition text."""
from contextlib import contextmanager
from time import perf_counter
from unittest.mock import patch


@contextmanager
def instrument(replay):
    from wuwa_score.ocr import EchoReader

    reads = []
    original = EchoReader.read
    detect = EchoReader._read_boxes

    def elapsed():
        return round((perf_counter() - replay.origin) * 1000, 1)

    def read(reader, *args, **kwargs):
        record = dict(start=elapsed(), detectors=[])
        reads.append(record)
        hits = reader.grid_hits
        echo = original(reader, *args, **kwargs)
        record.update(end=elapsed(), found=echo is not None, grids=reader.grid_hits-hits)
        return echo

    def boxes(reader, key, *args, **kwargs):
        start = elapsed()
        result = detect(reader, key, *args, **kwargs)
        reads[-1]["detectors"].append([str(key), round(elapsed()-start, 1)])
        return result

    with patch.object(EchoReader, "read", read), patch.object(EchoReader, "_read_boxes", boxes):
        yield reads
