import math
import unittest
from unittest.mock import patch

from wuwa_score.recognition import StatRow
from wuwa_score.scoring import calculate_echo_score, format_probability, format_rare_probability


class TestPotentialScoreProbability(unittest.TestCase):
    def score(self, weights, *existing, **goals):
        template = {"score_max": [50, 50, 50], "sub_props": weights}
        rows = tuple(StatRow(name, 7.9, "7.9%") for name in existing)
        with patch("wuwa_score.scoring._selected_template", return_value=template):
            return calculate_echo_score("测试模板", 1, (), rows, **goals)

    def test_adaptive_cutoff_uses_same_main_stats_and_remaining_rolls(self):
        main = (StatRow("攻击%", 18, ""), StatRow("生命", 2280, ""))
        defense = StatRow("防御", 50, "")
        hp = StatRow("生命", 360, "")
        crit = StatRow("暴击", 6.9, "")

        def evaluate(*rows, **kwargs):
            return calculate_echo_score("通用", 1, main, rows, **kwargs)

        fresh = evaluate()
        self.assertAlmostEqual(fresh.target_probability, .002071819744, places=10)
        self.assertIn("建议继续", fresh.advice)
        self.assertIn("建议继续", evaluate(defense).advice)
        promising = evaluate(defense, crit)
        weak = evaluate(defense, hp)
        self.assertAlmostEqual(promising.threshold_percent, fresh.target_probability * 100 * .2 * 3 / 5)
        self.assertEqual(promising.threshold_percent, weak.threshold_percent)
        self.assertIn("建议继续", promising.advice)
        self.assertIn("建议停止", weak.advice)
        self.assertLess(evaluate(target=45).threshold_percent, fresh.threshold_percent)
        self.assertIn("建议继续", evaluate(target=45).advice)

    def test_late_roll_cutoffs_track_fresh_odds(self):
        weights = {"暴击": 1}
        fresh = self.score(weights, target=9.9).target_probability
        stats = ("攻击%", "共鸣效率", "生命%", "防御%")
        for count, factor in enumerate((.20, .16, .12, .12, .16)):
            result = self.score(weights, *stats[:count], target=9.9)
            self.assertAlmostEqual(result.threshold_percent, fresh * 100 * factor)

    def test_expensive_final_stages_can_stop_even_with_possible_target(self):
        main = (StatRow("暴击", 22, ""), StatRow("攻击", 150, ""))
        rows = (StatRow("防御%", 10, ""), StatRow("生命%", 7.9, ""), StatRow("防御", 60, ""))
        result = calculate_echo_score("通用", 4, main, rows, target=30)
        self.assertAlmostEqual(result.target_probability * 100, 1.0009493)
        self.assertAlmostEqual(result.threshold_percent, 1.2470453)
        self.assertEqual(result.advice, "建议停止")

    def test_simulation_refunds_only_failed_pieces(self):
        from scripts.benchmark_tuning import resources
        # One failed +5 for each successful +10.
        self.assertEqual(resources([0, 0, .5], [0, .5, 0]), (2, 27, 17625))

    def test_target_uses_all_qualifying_tiers_and_threshold(self):
        existing = ("攻击%", "共鸣效率", "生命%", "防御%")
        result = self.score({"暴击": 1}, *existing, target=9.9)
        self.assertAlmostEqual(result.target_probability, .06 / 9)
        self.assertIn("建议继续", result.advice)
        self.assertEqual(result.expected_score, round((6.9 * 210 + 8.7 * 72 + 10.2 * 18) / 300 / 9, 2))
        result = self.score({"暴击": 1}, *existing, target=6.3)
        self.assertAlmostEqual(result.target_probability, 1 / 9)
        self.assertIn("建议继续", result.advice)

    def test_two_slots_require_both_distinct_types(self):
        result = self.score({"暴击": 1, "暴击伤害": 1}, "攻击%", "生命%", "防御%", target=31.5)
        self.assertAlmostEqual(result.target_probability, .03 ** 2 / math.comb(10, 2))
        self.assertEqual(result.potential_score, 31.5)

    def test_target_boundaries(self):
        self.assertIn("已达标", self.score({}, target=0).advice)
        self.assertIn("开满也达不到目标", self.score({}, target=.01).advice)
        done = self.score({}, "攻击%", "生命%", "防御%", "暴击", "共鸣效率")
        self.assertEqual(done.target_probability, 0)
        self.assertIn("已调谐完", done.advice)

    def test_last_slot_uses_the_types_own_top_tier_odds(self):
        for name, top_tier in (("暴击", .03), ("攻击", 3 / 103), ("防御", 9 / 103)):
            with self.subTest(name=name):
                score = self.score({name: 1}, "攻击%", "共鸣效率", "生命%", "防御%")
                self.assertAlmostEqual(top_tier / 9, score.potential_score_probability)

    def test_counts_every_type_and_tier_that_ties_after_truncation(self):
        score = self.score(
            {"攻击": .0003, "防御": .00025}, "攻击%", "共鸣效率", "生命%", "防御%"
        )
        self.assertEqual(.01, score.potential_score)
        self.assertAlmostEqual((96 / 103 + 1) / 9, score.potential_score_probability)

    def test_required_types_and_interchangeable_final_type(self):
        score = self.score(
            {"暴击": 2, "暴击伤害": 1, "攻击%": 1, "生命%": 1}, "重击", "共鸣效率"
        )
        self.assertAlmostEqual(53.6, score.potential_score)
        expected = .03 ** 2 * (2 * 3 / 103) / math.comb(11, 3)
        self.assertAlmostEqual(expected, score.potential_score_probability)

    def test_finished_echo_and_zero_weight_template(self):
        complete = self.score({"暴击": 1}, "攻击%", "共鸣效率", "生命%", "防御%", "重击")
        self.assertEqual(complete.current_score, complete.potential_score)
        self.assertEqual(1, complete.potential_score_probability)
        self.assertEqual(1, self.score({}).potential_score_probability)

    def test_rare_nonzero_chance_has_a_nonzero_display(self):
        score = self.score({"暴击": 1, "暴击伤害": 1, "攻击%": 1, "生命%": 1, "防御%": 1})
        expected = .03 ** 2 * (3 / 103) ** 3 / math.comb(13, 5)
        self.assertAlmostEqual(expected, score.potential_score_probability, places=16)
        self.assertEqual("< 0.001%", format_probability(score.potential_score_probability))

    def test_rare_probability_displays_one_in_n(self):
        for probability, label in ((0, "0.00%"), (.01, "1.00%"), (.02, "2.00%"),
                                   (.0099, "1/101"), (.008412648, "1/119"), (.001, "1/1000")):
            with self.subTest(probability=probability):
                self.assertEqual(format_rare_probability(probability), label)

    def test_large_denominators_round_and_carry_to_the_next_unit(self):
        for denominator, label in (
            (1_001, "1/1千"), (1_499, "1/1千"), (1_500, "1/2千"),
            (8_123, "1/8千"), (9_499, "1/9千"), (9_500, "1/1万"),
            (55_000, "1/6万"), (1_000_000, "1/100万"),
            (99_994_999, "1/9999万"), (99_995_000, "1/1亿"), (150_000_000, "1/2亿"),
        ):
            with self.subTest(denominator=denominator):
                self.assertEqual(format_rare_probability(1 / denominator), label)

    def test_probability_display_at_threshold(self):
        self.assertEqual("0.00%", format_probability(0))
        self.assertEqual("< 0.001%", format_probability(0.00000999))
        self.assertEqual("0.001%", format_probability(0.00001))
        self.assertEqual("0.004%", format_probability(0.00004))
        self.assertEqual("0.01%", format_probability(0.0001))
