"""Exact tuning policy comparison, with equally likely types and weighted tiers."""
import argparse
from collections import Counter
from itertools import combinations

import numpy as np

from wuwa_score.recognition import StatRow
from wuwa_score.scoring import (AUTO_FACTOR, SUBSTAT_TIERS, _SUBSTAT_TIER_WEIGHTS, _score_rows,
                                _selected_template, default_template)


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
    print(f"{cost} COST, fresh {base:.6%}")
    if not base:
        return
    # Propagate only paths that survive every earlier decision.
    for factor in (0, .1, AUTO_FACTOR, .25, .5, 1, "20%"):
        initial = np.zeros_like(done)
        initial[gap] = 1
        paths = {frozenset(): initial}
        wins = attempts = 0
        for size in range(5):
            cutoff = .2 if factor == "20%" else base * factor * (5 - size) / 5
            following = {}
            for used, mass in paths.items():
                wins += mass[0]
                mass[0] = 0
                prob = chances[used]
                mass[(prob <= 0) | (prob < cutoff * (1 - 1e-12))] = 0
                if not mass.any():
                    continue
                attempts += mass.sum()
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
        wins += sum(mass[0] for mass in paths.values())
        if factor == 0:
            np.testing.assert_allclose(wins, base, rtol=1e-10, atol=0)
        print(f"factor={factor} retained={wins/base:.3%} rolls={attempts:.4f}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=float, default=40)
    parser.add_argument("--template", default=default_template())
    args = parser.parse_args()
    for cost, primary in [(1, "攻击%"), (3, "热熔伤害加成"), (4, "暴击")]:
        benchmark(args.template, cost, primary, args.target)
