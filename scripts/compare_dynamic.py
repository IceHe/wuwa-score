"""Compare the same live scanner with OCR fast paths enabled and disabled."""
import argparse
import json
import os
import subprocess
import sys


def aggregate(runs):
    """Pool event counts; never average percentiles from successful reads."""
    groups = {}
    for key in runs[0]["groups"]:
        rows = [run["groups"][key] for run in runs]
        n = sum(row["n"] for row in rows)
        if any(row["n"] != rows[0]["n"] for row in rows):
            raise ValueError("mismatched replay case counts")
        # Repeated playback of the same timeline has identical denominators.
        groups[key] = dict(
            n=n,
            first=n - sum(row["first"]["missed"] for row in rows),
            confirmed=n - sum(row["confirmed"]["missed"] for row in rows),
            confirmed_per_run=[row["n"] - row["confirmed"]["missed"] for row in rows],
            within200=sum(row["confirmed"]["within200"] for row in rows),
            within400=sum(row["confirmed"]["within400"] for row in rows),
            coverage_pct=round(sum(row["confirmed_coverage_pct"] for row in rows) / len(rows), 2),
            wrong_or_stale_ms=sum(row["wrong_or_stale_ms"] for row in rows),
            wrong_events=sum(row["wrong_events"] for row in rows),
            incorrect_previews=sum(row["incorrect_previews"] for row in rows),
        )
    return groups


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--gpu", action="store_true")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--manifest")
    source.add_argument("--count", type=int, default=24)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("rounds must be positive")
    cmd = [sys.executable, "-m", "scripts.benchmark_dynamic"]
    cmd += ["--manifest", args.manifest] if args.manifest else ["--count", str(args.count)]
    if args.gpu:
        cmd.append("--gpu")
    runs = {"on": [], "off": []}
    for i in range(args.rounds * 2):
        enabled = i % 2 == 0
        env = dict(os.environ, WUWA_OCR_FAST=str(int(enabled)), WUWA_OCR_GRID="1", WUWA_OCR_BURST="1")
        output = subprocess.check_output(cmd, env=env)
        runs["on" if enabled else "off"].append(json.loads(output))
    print(json.dumps(dict(summary={mode: aggregate(data) for mode, data in runs.items()}, runs=runs)))


if __name__ == "__main__":
    main()
