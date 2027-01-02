from dataclasses import replace
from unittest import TestCase
from unittest.mock import patch

from wuwa_score import scoring
from wuwa_score.analysis_window import comparison_rows
from wuwa_score.recognition import Echo, StatRow
from wuwa_score.scoring import (calculate_echo_score, default_template, double_crit_target_probability,
                                next_rolls, rank_templates)


def sample(count=3):
    main = (StatRow("攻击%", 30, "30%"), StatRow("攻击", 100, "100"))
    rows = (StatRow("暴击", 7.5, "7.5%"), StatRow("攻击%", 8.6, "8.6%"),
            StatRow("重击", 7.1, "7.1%"), StatRow("攻击", 40, "40"),
            StatRow("防御", 50, "50"))
    return Echo(3, main, rows[:count])


class TestAnalysis(TestCase):
    def test_rankings_match_full_score_and_skip_forecast(self):
        echo = sample()
        with patch.object(scoring, "_remaining_distribution", side_effect=AssertionError):
            ranked = rank_templates(echo)
        self.assertNotIn(default_template(), dict(ranked))
        self.assertEqual(ranked, sorted(ranked, key=lambda pair: (-pair[1], pair[0])))
        best = {}
        for name, (role, _, _) in scoring._catalog.options.items():
            if role != "default":
                score = calculate_echo_score(name, echo.cost, echo.main_rows, echo.sub_rows)
                key = name.split("（")[0] if role in scoring.ROLE_NOTES else role
                best[key] = max(best.get(key, 0), score.current_score)
        self.assertEqual(len(best), len(ranked))
        self.assertEqual(best, {name if name in best else scoring._catalog.options[name][0]: points
                                for name, points in ranked})
        for name in ("雷主", "风主", "光主", "暗主"):
            self.assertIn(name, dict(ranked))

    def test_hint_prioritizes_conditional_odds_over_average_gain(self):
        echo = sample(4)
        rolls = [scoring.NextRoll("攻击%", 1, 10, 6, 1, .25, 6),
                 scoring.NextRoll("共鸣技能", 3, 8, 5, 1, .3, 5)]
        with patch.object(scoring, "next_rolls", return_value=rolls):
            self.assertEqual(scoring.best_next_roll(default_template(), echo, 35), rolls[1])
        self.assertIsNone(scoring.best_next_roll(default_template(), sample(5), 35))
        self.assertIsNone(scoring.best_next_roll(default_template(), replace(echo, review="复核中"), 35))

    def test_hint_favors_crit_rate_on_ties_and_uses_available_stats(self):
        template = default_template()
        for count, name in ((0, "暴击"), (1, "暴击伤害")):
            with self.subTest(count=count):
                self.assertEqual(scoring.best_next_roll(template, sample(count), 35).name, name)

        crit_rate = scoring.NextRoll("暴击", 1, 10, 6, 1, .25, 6)
        crit_damage = scoring.NextRoll("暴击伤害", 1, 10, 6, 1, .25, 6)
        for better_damage in (replace(crit_damage, target_probability=.3), replace(crit_damage, mean=7)):
            with patch.object(scoring, "next_rolls", return_value=[crit_rate, better_damage]):
                self.assertEqual(scoring.best_next_roll(template, sample(0), 35), better_damage)

    def test_next_roll_median_uses_tier_probabilities(self):
        template = {"score_max": [50] * 3, "sub_props": {"暴击": 2, "防御": 1}}
        with patch.object(scoring, "_selected_template", return_value=template):
            rolls = {roll.name: roll for roll in next_rolls("test", sample(0), 35)}
        self.assertEqual(rolls["暴击"].median, 15)
        self.assertEqual(rolls["防御"].median, 50)
        self.assertNotEqual(rolls["暴击"].median, rolls["暴击"].mean)

    def test_next_rolls_reconstruct_overall_forecast(self):
        for count in range(5):
            echo = sample(count)
            for target in (0, 32.51, 50):
                score = calculate_echo_score(default_template(), 3, echo.main_rows, echo.sub_rows, target=target)
                rolls = next_rolls(default_template(), echo, target)
                self.assertEqual({r.name for r in rolls},
                                 set(scoring.SUBSTAT_TIERS) - {r.stat_name for r in echo.sub_rows})
                self.assertAlmostEqual(sum(r.target_probability for r in rolls) / len(rolls),
                                       score.target_probability, places=10)
                gain = sum(r.mean for r in rolls) / len(rolls)
                self.assertAlmostEqual(score.current_score + gain * (5 - count), score.expected_score, delta=.00501)
        self.assertEqual(next_rolls(default_template(), sample(5), 40), [])

    def test_joint_crit_probability_accounts_for_scoring_and_missing_slots(self):
        template = {"score_max": [50] * 3, "sub_props": {"暴击": 2, "暴击伤害": 1}}
        with patch.object(scoring, "_selected_template", return_value=template):
            def chance(rows, target):
                return double_crit_target_probability("test", Echo(3, (), tuple(rows)), target)
            other = sample(5).sub_rows[1:]
            crit = StatRow("暴击", 10.5, "10.5%")
            damage = StatRow("暴击伤害", 21, "21%")
            self.assertEqual(chance(other, 0), 0)
            self.assertAlmostEqual(chance(other[:3], 42), .03 ** 2 / 45)
            self.assertAlmostEqual(chance(other[:3] + (crit,), 42), .03 / 9)
            self.assertEqual(chance(other[:3] + (crit, damage), 42), 1)
            self.assertEqual(chance(other[:3] + (crit, damage), 42.01), 0)
            self.assertAlmostEqual(chance((), 0), 5 * 4 / (13 * 12))

    def test_joint_never_exceeds_either_marginal(self):
        for n in range(6):
            echo = sample(n)
            score = calculate_echo_score(default_template(), 3, echo.main_rows, echo.sub_rows, target=30)
            joint = double_crit_target_probability(default_template(), echo, 30)
            self.assertLessEqual(joint, min(score.double_crit_probability, score.target_probability) + 1e-12)
            self.assertAlmostEqual(double_crit_target_probability(default_template(), echo, 0),
                                   score.double_crit_probability)

    def test_sonata_template_uses_role_fit_then_compatible_main_stat(self):
        self.assertIsNone(scoring.template_for_echo_set(Echo(4, (), (), set_name="未知套装")))
        for set_name, cost, main, expected in (
            ("衔梦照世之心", 4, "暴击", "心"),
            ("凌冽决断之心", 4, "暴击", "珂莱塔"),
            ("碎梦亡鬼之魇", 4, "暴击", "露西"),
            ("羽落空尘之歌", 3, "冷凝伤害加成", "洛瑟菈-霜渐-羽落"),
            ("羽落空尘之歌", 4, "治疗效果加成", "穗穗"),
        ):
            with self.subTest(set_name=set_name):
                echo = Echo(cost, (StatRow(main, 22, ""),), (), set_name=set_name)
                self.assertEqual(scoring.template_for_echo_set(echo), expected)

    def test_alignment_distinguishes_main_from_sub_and_ignores_order(self):
        first = sample()
        other = replace(first, sub_rows=first.sub_rows[1:][::-1])
        a = calculate_echo_score(default_template(), 3, first.main_rows, first.sub_rows)
        b = calculate_echo_score(default_template(), 3, other.main_rows, other.sub_rows)
        rows = list(comparison_rows(first, a, other, b))
        self.assertEqual(len(rows), 5)
        self.assertEqual(rows[2][2], "—")
        self.assertEqual(rows[3], ("攻击%", "8.6%", "8.6%", "0.00"))
        self.assertAlmostEqual(sum(float(row[3]) for row in rows), b.current_score - a.current_score)
