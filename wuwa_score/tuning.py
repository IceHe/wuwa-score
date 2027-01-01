"""Minimum expected cost per successful echo, without rerolls."""

from collections import Counter
from functools import lru_cache
from itertools import combinations
from typing import NamedTuple

DEFAULT_DEPTH = "标准"
DEPTHS = {
    "快速": "只给出继续或停止的建议。",
    "标准": "两种选择成本接近时，用黄色提示。",
    "深入": "先给出标准建议，再分析胚子权重临界值。",
}


class Cutoff(NamedTuple):
    keep: int
    definite_keep: int
    possible_keep: int


DEFAULT_STRATEGY = "节省调谐器"
PRESETS = {
    DEFAULT_STRATEGY: ((20, 1, 0), "经验充足时忽略密音筒消耗，兼顾胚子成本。"),
    "均衡": ((20, 1, 5), "兼顾胚子、调谐器和经验，适合新玩家。"),
    "节省经验": ((20, 1, 15), "经验紧缺时，更谨慎地投入密音筒。"),
    "珍惜胚子": ((75, 1, 0), "胚子难补时多给机会，忽略密音筒消耗。"),
}
DEFAULT_WEIGHTS = PRESETS[DEFAULT_STRATEGY][0]


def validate_weights(values):
    if not isinstance(values, (list, tuple)) or len(values) != 3:
        raise ValueError
    weights = tuple(float(v) for v in values)
    if not all(0 <= v <= 1e6 for v in weights) or not any(weights[1:]):
        raise ValueError
    return weights


def distribution(scores, weights):
    counts = Counter()
    for score, weight in zip(scores, weights, strict=True):
        counts[score] += weight
    total = sum(weights)
    return tuple((gain, count / total) for gain, count in sorted(counts.items()))


def _costs(weights):
    _, tuner, tube = validate_weights(weights)
    # Per-step net costs after recycling. A kept +25 adds a constant to every policy.
    return [7 * tuner + xp * tube for xp in (.3, .6, 1.1, 2, 3.3)]


def _evaluator(pool, gap, costs, start=0):
    """Build just the layers reachable from this pool, including a forced first roll."""
    import numpy as np

    # At four rolls the next decision depends only on a tail probability.
    # Earlier layers sum shifted child arrays, indexed by deficit in cents.
    layers = []
    tails = {}
    for rolls in set(pool):
        mass = np.zeros(gap + 1)
        for gain, prob in rolls:
            mass[min(gap, gain)] += prob
        tails[rolls] = mass[::-1].cumsum()[::-1]

    for depth in range(4, start - 1, -1):
        layer = []
        for state in set(combinations(pool, len(pool) - (depth - start))):
            limit = min(gap, sum(sorted((r[-1][0] for r in state), reverse=True)[:5-depth]))
            if depth == 4:
                layer.append((state, sum(tails[r][:limit+1] for r in state) / len(state)))
                continue
            transitions = []
            for rolls, count in Counter(state).items():
                i = state.index(rolls)
                child = state[:i] + state[i+1:]
                transitions.append((child, [(min(g, limit), p * count / len(state)) for g, p in rolls]))
            layer.append((state, limit, transitions))
        layers.append(layer)

    def evaluate(reward, policy=None, detailed=False):
        # Value above abandoning immediately. Fresh attempts also pay for a blank.
        values = {}
        for depth, layer in zip(range(4, start - 1, -1), layers):
            parent = {}
            for state, *data in layer:
                if depth == 4:
                    value = data[0] * reward
                else:
                    limit, transitions = data
                    value = np.zeros(limit + 1)
                    for child, outcomes in transitions:
                        future = values[child]
                        for gain, prob in outcomes:
                            if gain:
                                value[:gain] += prob * future[0]
                            value[gain:gain+len(future)] += prob * future[:limit+1-gain]
                value -= costs[depth]
                if policy is not None:
                    # Monotonic in deficit. Three indices encode the entire decision
                    # band without retaining the per-cent value arrays.
                    keep = int(np.count_nonzero(value > 0)) - 1
                    definite = possible = keep
                    if detailed:
                        margin = costs[depth] * .10
                        definite = int(np.count_nonzero(value > margin)) - 1
                        possible = int(np.count_nonzero(value >= -margin)) - 1
                    policy[state] = Cutoff(keep, definite, possible)
                if depth > start:
                    np.maximum(value, 0, out=value)
                parent[state] = value
            values = parent
        return values[pool][gap]

    return evaluate


def _break_even(evaluate, costs, blank, chance, policy=None, detailed=False, cancelled=None):
    # Solve for the break-even reward. The value is convex and piecewise linear.
    reward = (blank + sum(costs)) / chance
    previous = None
    for _ in range(24):
        if cancelled and cancelled.is_set():
            return None
        y = evaluate(reward, policy, detailed) - blank
        if abs(y) <= 1e-9 * (blank + costs[0]):
            break
        if previous is None:
            step = y / chance
        else:
            last, residual = previous
            step = y * (last - reward) / (residual - y)
        previous = reward, y
        if reward - step == reward:
            break
        reward -= step
    return reward


@lru_cache(maxsize=16)
def solve(pool, gap, weights, fresh, detailed=True):
    """Cache only the cutoffs. The pool includes all tier scores and probabilities."""
    costs = _costs(weights)
    policy = {}
    _break_even(_evaluator(pool, gap, costs), costs, weights[0], fresh, policy, detailed)
    return policy


def blank_threshold(pool, gap, weights, remaining, needed, chance, *, cancelled=None):
    """Invert the decision with respect to blank cost, holding the other prices fixed.

    At the reward where this item's next roll breaks even, the value of
    starting fresh equals the blank price that would produce that reward.
    Both values increase with reward. A negative price means always continue.
    """
    costs = _costs(weights)
    spent = len(pool) - len(remaining)
    reward = _break_even(_evaluator(remaining, needed, costs, spent), costs[spent:],
                         0, chance, cancelled=cancelled)
    if reward is None or (cancelled and cancelled.is_set()):
        return None
    return _evaluator(pool, gap, costs)(reward).item()
