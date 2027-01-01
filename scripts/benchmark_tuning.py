"""Exact tuning policy comparison, with equally likely types and weighted tiers."""
import argparse
from collections import Counter
from itertools import combinations

import numpy as np

from wuwa_score.recognition import StatRow
from wuwa_score import tuning
from wuwa_score.scoring import (SUBSTAT_TIERS, _SUBSTAT_TIER_WEIGHTS, _score_rows,
                                _selected_template, default_template)


# Cumulative tube XP, rounded to 500. Failed pieces are recycled.
XP = (0, 4500, 16500, 40000, 79500, 143000)
OLD = (.20, .16, .12, .12, .16)
REFUNDS = (0, 3000, 12000, 30000, 59500, 106500)


def resources(wins, losses):
    # Per successful piece, including all failed starts before the first win.
    def net(cost, refund):
        return sum(cost[i] * won + (cost[i] - refund[i]) * lost
                   for i, (won, lost) in enumerate(zip(wins, losses, strict=True))) / sum(wins)

    return 1 / sum(wins), net(range(0, 51, 10), range(0, 16, 3)), net(XP, REFUNDS)


def benchmark(template, cost, primary, target):
    main = (StatRow(primary, 0, ""), StatRow("生命" if cost == 1 else "攻击", 0, ""))
    scores, score = _score_rows(_selected_template(template), cost, main, ())
    gap = round(target * 100) - round(sum(scores) * 100)
    if gap <= 0:
        raise ValueError("Main stats already meet target")
    rolls = {}
    for name, tiers in SUBSTAT_TIERS.items():
        weights = _SUBSTAT_TIER_WEIGHTS[name]
        points = Counter()
        for value, weight in zip(tiers, weights, strict=True):
            points[min(gap, round(score(name, value) * 100))] += weight
        rolls[name] = [(gain, w / sum(weights)) for gain, w in points.items()]

    # For every prefix set, index by points still needed. The next type
    # is uniform among unused ones. Work backwards from the fifth roll.
    chances = {}
    done = np.zeros(gap + 1)
    done[0] = 1
    for size in reversed(range(5)):
        for names in combinations(rolls, size):
            used = frozenset(names)
            prob = chances[used] = np.zeros_like(done)
            for name in rolls.keys() - used:
                future = chances.get(used | {name}, done)
                for gain, weight in rolls[name]:
                    prob[:gain] += weight
                    prob[gain:] += future[:len(prob)-gain] * weight
            prob /= len(rolls) - size
    base = chances[frozenset()][gap]
    print(f"{template} {cost} COST {primary} target={target} fresh={base:.6%}", flush=True)
    if not base:
        return
    costs = {}
    distributions = {name: tuple(sorted(outcomes)) for name, outcomes in rolls.items()}

    def remaining(used):
        return tuple(sorted(o for name, o in distributions.items() if name not in used))

    for label in ("possible", "old", *tuning.PRESETS):
        policy = None
        if label in tuning.PRESETS:
            policy = tuning.solve(remaining(()), gap, tuning.PRESETS[label][0], base)
        initial = np.zeros_like(done)
        initial[gap] = 1
        paths = {frozenset(): initial}
        wins, losses = np.zeros(6), np.zeros(6)
        for size in range(5):
            cutoff = base * OLD[size] if label == "old" else 0
            following = {}
            for used, mass in paths.items():
                wins[5] += mass[0]
                mass[0] = 0
                prob = chances[used]
                stop = (prob <= 0) | (prob < cutoff * (1 - 1e-12))
                if size and policy:
                    stop = np.arange(len(mass)) > policy[remaining(used)].keep
                losses[size] += mass[stop].sum()
                mass[stop] = 0
                if not mass.any():
                    continue
                if size == 4:
                    wins[5] += mass @ prob
                    losses[5] += mass @ (1 - prob)
                    continue
                mass /= len(rolls) - size
                for name in rolls.keys() - used:
                    child = used | {name}
                    if child not in following:
                        following[child] = np.zeros_like(done)
                    out = following[child]
                    for gain, weight in rolls[name]:
                        out[0] += mass[:gain+1].sum() * weight
                        out[1:len(out)-gain] += mass[gain+1:] * weight
            paths = following
        np.testing.assert_allclose(sum(wins) + sum(losses), 1, atol=1e-10, rtol=0)
        if label == "possible":
            np.testing.assert_allclose(sum(wins), base, rtol=1e-10, atol=0)
        echoes, tuners, xp = costs[label] = resources(wins, losses)
        if policy:
            weights = tuning.PRESETS[label][0]
            def weighted(result):
                e, t, x = result
                return e * weights[0] + t * weights[1] + x / 5000 * weights[2]
            if weighted(costs[label]) > weighted(costs["old"]) * (1 + 1e-8):
                raise AssertionError(f"{label} more expensive than legacy policy")
        print(f"{label} retained={sum(wins)/base:.3%} echoes={echoes:.2f} tuners={tuners:.2f} xp={xp:.0f}", flush=True)


    return costs


def suite():
    changes = []
    for template in ("通用", "安娜-通用", "弗洛洛-通用"):
        for target in (30, 35, 40, 45):
            for cost, primary in MAINS:
                costs = benchmark(template, cost, primary, target)
                if costs:
                    changes.append([np.array(costs[label]) / costs["old"] - 1
                                    for label in tuning.PRESETS])
    for label, values in zip(tuning.PRESETS, np.array(changes).transpose(1, 0, 2), strict=True):
        echoes, tuners, xp = values.mean(axis=0)
        print(f"{label} n={len(values)} echoes={echoes:+.3%} tuners={tuners:+.3%} xp={xp:+.3%} "
              f"max_echo_increase={values[:, 0].max():.3%} xp_saved={sum(values[:, 2] < -1e-10)}")


MAINS = [(1, "攻击%"), (3, "热熔伤害加成"), (4, "暴击")]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=float, default=40)
    parser.add_argument("--template", default=default_template())
    parser.add_argument("--suite", action="store_true", help="Compare 36 predefined scenarios")
    args = parser.parse_args()
    if args.suite:
        suite()
    else:
        for cost, primary in MAINS:
            benchmark(args.template, cost, primary, args.target)
