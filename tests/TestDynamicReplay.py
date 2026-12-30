import unittest
from dataclasses import replace
from unittest.mock import patch

from PIL import Image

from scripts.benchmark_dynamic import Replay, stress, summarize
from scripts.compare_dynamic import aggregate
from wuwa_score.recognition import Echo, StatRow
from wuwa_score.scanner import Update


def label(t, value):
    return dict(start=t, ready=t + 50, group="test",
                current=dict(cost=1, main=[], sub=[["暴击", value]]))


def output(value, review=""):
    row = StatRow("暴击", value, "")
    return Update("", Echo(1, (), (row,), review=review))


class TestDynamicReplay(unittest.TestCase):
    def test_cold_rotation_moves_the_time_budget_without_changing_labels(self):
        first = []
        for rotation in range(3):
            _, cases, end = stress(3, rotation, cold=True)
            self.assertEqual(end, 2340)
            self.assertEqual(cases[0]["ready"], 80)
            self.assertEqual(cases[0]["group"], ("1200", "600", "300")[rotation])
            first.append(cases[0]["current"])
        self.assertEqual(first, [first[0]] * 3)

    def test_reject_invalid_recording(self):
        frame = Image.new("RGB", (32, 32))
        for frames, cases in [
            ([(0, frame), (0, frame)], [label(0, 6.3)]),
            ([(0, frame)], [label(0, 6.3), label(45, 7.5)]),
            ([(0, frame), (100, Image.new("RGB", (64, 64)))], [label(0, 6.3)]),
        ]:
            with self.assertRaises(ValueError):
                Replay(frames, cases, 300)

    def test_skip_frames_even_when_worker_never_publishes(self):
        frames = [(i, Image.new("RGB", (32, 32))) for i in (0, 100, 200)]
        replay = Replay(frames, [label(0, 6.3)], 300)
        with patch("scripts.benchmark_dynamic.perf_counter", side_effect=[10, 10, 10.25, 10.33]):
            replay.capture()  # Model load
            self.assertIs(replay.capture()[0], frames[0][1])
            self.assertIs(replay.capture()[0], frames[2][1])
            self.assertIsNone(replay.capture())
        self.assertTrue(replay.stop.is_set())
        self.assertEqual(replay.seen, {0, 2})

    def test_wrong_stale_and_late_do_not_count_as_successes(self):
        cases = [label(0, 6.3), label(500, 7.5), label(1000, 9.3)]
        events = [(60, output(6.3, "复核中")), (120, output(6.3)),
                  (620, Update("", clear=True, analyzing=True)),
                  (660, output(7.5, "复核中")), (1050, output(7.5)),
                  (1200, Update("", clear=True)), (1500, output(9.3))]
        result = summarize(cases, 1500, events)["test"]
        self.assertEqual(result["n"], 3)
        self.assertEqual(result["first"]["missed"], 1)
        self.assertEqual(result["confirmed"]["missed"], 2)
        self.assertEqual(result["confirmed"]["success_p95_ms"], 70)
        self.assertEqual(result["wrong_events"], 1)
        self.assertEqual(result["wrong_or_stale_ms"], 70 + 150)
        self.assertEqual(result["confirmed_coverage_pct"], round(380 / 1350 * 100, 2))

    def test_pooled_results_keep_rounds_with_no_successes(self):
        runs = [dict(groups=summarize([label(0, 6.3)], 500, events))
                for events in ([], [(50, output(6.3))])]
        group = aggregate(runs)["test"]
        self.assertEqual(group["n"], 2)
        self.assertEqual(group["confirmed_per_run"], [0, 1])
        self.assertEqual(group["coverage_pct"], 50)
        self.assertEqual(group["within200"], 1)

    def test_incomplete_or_early_answers_cannot_confirm(self):
        event = output(6.3)
        incomplete = replace(event, echo=replace(event.echo, comparison_pending=True))
        result = summarize([label(0, 6.3)], 500,
                           [(10, event), (50, incomplete), (100, output(7.5, "复核中"))])["test"]
        self.assertEqual(result["transition_outputs"], 1)
        self.assertEqual(result["incorrect_previews"], 1)
        self.assertEqual(result["first"]["missed"], 1)
        self.assertIsNone(result["confirmed"]["success_p50_ms"])
        self.assertEqual(result["confirmed_coverage_pct"], 0)
