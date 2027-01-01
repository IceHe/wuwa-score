"""Minimum expected cost per successful echo, without rerolls."""

from collections import Counter
from functools import lru_cache
from itertools import combinations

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


@lru_cache(maxsize=16)
def solve(pool, gap, weights, fresh):
    """Map remaining roll distributions to the largest deficit worth pursuing.

    Pool entries include all tiers and probabilities, so equal types can share
    states, and template updates automatically invalidate the right entries.
    """
    import numpy as np

    blank, tuner, tube = validate_weights(weights)
    # Net cost after recycling. A kept +25 piece adds the same refund correction
    # to every strategy, so it drops out of the comparison.
    costs = [7 * tuner + xp * tube for xp in (.3, .6, 1.1, 2, 3.3)]
    # At four rolls the next decision depends only on a tail probability.
    # Earlier layers sum shifted child arrays, indexed by deficit in cents.
    layers = []
    tails = {}
    for rolls in set(pool):
        mass = np.zeros(gap + 1)
        for gain, prob in rolls:
            mass[min(gap, gain)] += prob
        tails[rolls] = mass[::-1].cumsum()[::-1]

    for depth in range(4, -1, -1):
        layer = []
        for state in set(combinations(pool, len(pool) - depth)):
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

    def evaluate(reward, policy):
        # Value above abandoning immediately. Fresh attempts also pay for a blank.
        values = {}
        for depth, layer in zip(range(4, -1, -1), layers):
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
                # Value decreases with the score deficit. Keep only a cutoff per state.
                policy[state] = int(np.count_nonzero(value > 0)) - 1
                if depth:
                    np.maximum(value, 0, out=value)
                parent[state] = value
            values = parent
        return values[pool][gap] - blank

    # Solve for the break-even reward. The value is convex and piecewise linear.
    reward = (blank + sum(costs)) / fresh
    previous = None
    policy = {}
    for _ in range(24):
        y = evaluate(reward, policy)
        if abs(y) <= 1e-9 * (blank + costs[0]):
            break
        if previous is None:
            step = y / fresh
        else:
            last, residual = previous
            step = y * (last - reward) / (residual - y)
        previous = reward, y
        if reward - step == reward:
            break
        reward -= step
    return policy
