"""XW-UID-compatible score calculation for one Echo.

Adapted for wuwa-score from ok-wuthering-waves (feat-echo-score, 5b8253b1)
on 2026-11-22. See LICENSE.txt.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from fractions import Fraction
from functools import lru_cache
from itertools import accumulate, combinations
import json
import math
from pathlib import Path

from . import tuning
from .role_release import ROLE_RELEASE_ORDER
from .sonata import SONATA_TEMPLATES
from .template_aliases import ROLE_NOTES

TEMPLATE_FILE = Path(__file__).with_name("templates.json")
LOCAL_TEMPLATE_FILE = TEMPLATE_FILE.parents[1] / "cache" / "live-templates.json"
SCORE_PER_ECHO = 50.0
ELEMENT_NAMES = {"冷凝", "热熔", "导电", "气动", "衍射", "湮灭"}
SKILL_WEIGHT_INDEX = {
    "普攻伤害加成": 0,
    "重击伤害加成": 1,
    "共鸣技能伤害加成": 2,
    "共鸣解放伤害加成": 3,
}
_SHORT_SKILL_NAMES = {
    "普攻": "普攻伤害加成",
    "重击": "重击伤害加成",
    "共鸣技能": "共鸣技能伤害加成",
    "共鸣解放": "共鸣解放伤害加成",
}
SUBSTAT_TIERS = {
    "暴击": (6.3, 6.9, 7.5, 8.1, 8.7, 9.3, 9.9, 10.5),
    "暴击伤害": (12.6, 13.8, 15.0, 16.2, 17.4, 18.6, 19.8, 21.0),
    "攻击%": (6.4, 7.1, 7.9, 8.6, 9.4, 10.1, 10.9, 11.6),
    "防御%": (8.1, 9.0, 10.0, 10.9, 11.8, 12.8, 13.8, 14.7),
    "生命%": (6.4, 7.1, 7.9, 8.6, 9.4, 10.1, 10.9, 11.6),
    "攻击": (30.0, 40.0, 50.0, 60.0),
    "防御": (40.0, 50.0, 60.0, 70.0),
    "生命": (320.0, 360.0, 390.0, 430.0, 470.0, 510.0, 540.0, 580.0),
    "共鸣效率": (6.8, 7.6, 8.4, 9.2, 10.0, 10.8, 11.6, 12.4),
    "普攻": (6.4, 7.1, 7.9, 8.6, 9.4, 10.1, 10.9, 11.6),
    "重击": (6.4, 7.1, 7.9, 8.6, 9.4, 10.1, 10.9, 11.6),
    "共鸣技能": (6.4, 7.1, 7.9, 8.6, 9.4, 10.1, 10.9, 11.6),
    "共鸣解放": (6.4, 7.1, 7.9, 8.6, 9.4, 10.1, 10.9, 11.6),
}
MAX_SUBSTAT_VALUES = {name: tiers[-1] for name, tiers in SUBSTAT_TIERS.items()}

# Relative weights reproduce Kuro's published percentages rounded to four
# decimal places. The weights follow SUBSTAT_TIERS from lowest to highest.
_STANDARD_TIER_WEIGHTS = (7, 8, 21, 25, 18, 15, 6, 3)
_CRIT_TIER_WEIGHTS = (70, 70, 70, 24, 24, 24, 9, 9)
_SUBSTAT_TIER_WEIGHTS = {
    "暴击": _CRIT_TIER_WEIGHTS,
    "暴击伤害": _CRIT_TIER_WEIGHTS,
    "攻击%": _STANDARD_TIER_WEIGHTS,
    "防御%": _STANDARD_TIER_WEIGHTS,
    "生命%": _STANDARD_TIER_WEIGHTS,
    "攻击": (7, 54, 39, 3),
    "防御": (15, 46, 33, 9),
    "生命": _STANDARD_TIER_WEIGHTS,
    "共鸣效率": _STANDARD_TIER_WEIGHTS,
    "普攻": _STANDARD_TIER_WEIGHTS,
    "重击": _STANDARD_TIER_WEIGHTS,
    "共鸣技能": _STANDARD_TIER_WEIGHTS,
    "共鸣解放": _STANDARD_TIER_WEIGHTS,
}
MAX_MAINSTAT_VALUES = {
    1: (
        {"攻击%": 18.0, "生命%": 22.8, "防御%": 22.8},
        {"生命": 2280.0},
    ),
    3: (
        {
            "攻击%": 30.0,
            "生命%": 30.0,
            "防御%": 38.0,
            "共鸣效率": 32.0,
            "冷凝伤害加成": 30.0,
            "热熔伤害加成": 30.0,
            "导电伤害加成": 30.0,
            "气动伤害加成": 30.0,
            "衍射伤害加成": 30.0,
            "湮灭伤害加成": 30.0,
        },
        {"攻击": 100.0},
    ),
    4: (
        {
            "攻击%": 33.0,
            "生命%": 33.0,
            "防御%": 41.5,
            "暴击": 22.0,
            "暴击伤害": 44.0,
            "治疗效果加成": 26.0,
        },
        {"攻击": 150.0},
    ),
}


@dataclass(frozen=True)
class EchoScoreResult:
    cost: int
    row_scores: tuple[float, ...]
    current_score: float
    potential_score: float
    double_crit_probability: float
    potential_score_probability: float
    target: float
    target_probability: float
    expected_score: float
    advice: str
    continue_tuning: bool | None = None
    close_call: bool = False
    blank_threshold: float | None = None
    row_styles: tuple[str, ...] = ()
    main_warning: str = ""


def _build_template_options(templates):
    rows = [
        (str(char_id), variant, template)
        for char_id, variants in templates.items()
        for variant, template in variants.items()
    ]
    display_names = {
        (role, variant): template["name"] if role == "default" else template["name"].removesuffix("-通用")
        for role, variant, template in rows
    }
    source_counts = Counter(template["name"] for _, _, template in rows)
    display_counts = Counter(display_names.values())
    options, aliases = {}, {}
    for char_id, variant, template in rows:
        source_name = template["name"]
        display_name = display_names[char_id, variant]
        note = ROLE_NOTES.get(char_id)
        if note or display_counts[display_name] > 1:
            label = f"{display_name}（{note or char_id}）"
        else:
            label = display_name
        options[label] = (char_id, variant, template)
        if source_counts[source_name] == 1 and source_name != label:
            aliases[source_name] = label
        if note or source_counts[source_name] > 1:
            aliases[f"{source_name}（{char_id}）"] = label
        if note:
            aliases[f"{source_name}（{note}）"] = label
    return options, aliases


@dataclass(frozen=True)
class TemplateCatalog:
    options: dict[str, tuple[str, str, dict]]
    equipped: dict[str, str]
    aliases: dict[str, str]
    default: str
    source_timestamp: int = field(compare=False)
    source_path: Path = field(compare=False)

    def find(self, name):
        return name if name in self.options else self.aliases.get(name)

    def resolve(self, name):
        exact = self.find(name)
        if exact is not None:
            return exact
        if name == "通用":
            return self.default
        return next((label for label in self.options if label.startswith(f"{name}-")), self.default)


def _load_catalog(path):
    with path.open(encoding="utf-8") as snapshot:
        data = json.load(snapshot)
    templates = data["templates"]
    source = data.get("source")
    timestamp = source.get("commit_timestamp") if isinstance(source, dict) else None
    options, aliases = _build_template_options(templates)
    default = templates["default"]["default"]["name"]
    # Match the OKWW plugin's choice of the last variant for each character.
    equipped = {
        template["name"].partition("-")[0]: label
        for label, (_, _, template) in options.items()
        if label != default and "-" in template["name"]
    }
    return TemplateCatalog(options, equipped, aliases, default, timestamp if type(timestamp) is int else 0, path)


def _load_current_catalog():
    bundled = _load_catalog(TEMPLATE_FILE)
    if LOCAL_TEMPLATE_FILE.is_file():
        cached = _load_catalog(LOCAL_TEMPLATE_FILE)
        if cached.source_timestamp > bundled.source_timestamp:
            return cached
    return bundled


try:
    _catalog = _load_current_catalog()
except (OSError, ValueError, KeyError, TypeError, AttributeError):
    _catalog = _load_catalog(TEMPLATE_FILE)


def reload_templates(path=None):
    """Load the whole replacement before making it visible to OCR and scoring."""
    global _catalog
    updated = _load_current_catalog() if path is None else _load_catalog(path)
    changed = updated != _catalog
    _catalog = updated
    return changed


def default_template():
    return _catalog.default


def format_template_label(name, *, automatic=False, reused=False, user_specified=False):
    if reused:
        return f"{name}（沿用上次）"
    if automatic:
        return f"{name}（自动匹配）"
    if user_specified:
        return f"{name}（用户指定）"
    return name


def template_for_equipped_names(names):
    equipped = _catalog.equipped
    return next((equipped[name] for name in names if name in equipped), None)


def role_for_equipped_names(names):
    template = template_for_equipped_names(names)
    return _catalog.options[template][0] if template else None


def template_for_role_id(role_id, *, variant=None):
    return next((name for name, (role, mode, _) in reversed(_catalog.options.items())
                 if role == role_id and (variant is None or mode == variant)), None)


def template_for_echo_set(echo):
    """Pick the first preferred set template that accepts this main stat."""
    fallback = None
    for candidate in SONATA_TEMPLATES.get(echo.set_name, ()):
        role, _, variant = candidate.partition(":")
        name = template_for_role_id(role, variant=variant or None)
        if name is None:
            continue
        fallback = fallback or name
        _, warning = _stat_hints(_selected_template(name), echo.cost, echo.main_rows, ())
        if not warning:
            return name
    return fallback


def active_template_path():
    return _catalog.source_path


def template_names():
    """Return display labels newest first, keeping each role's variants together."""
    return sorted(_catalog.options, key=lambda label: (
        label == _catalog.default,
        ROLE_RELEASE_ORDER.get(_catalog.options[label][0], len(ROLE_RELEASE_ORDER)),
    ))


def tier_rates(name):
    weights = _SUBSTAT_TIER_WEIGHTS[name]
    total = sum(weights)
    return tuple((value, weight / total)
                 for value, weight in zip(SUBSTAT_TIERS[name], weights, strict=True))


def substat_tier(stat_name, value):
    """Return ``(tier, total_tiers)`` for the closest in-game roll value."""
    tiers = SUBSTAT_TIERS.get(stat_name)
    if not tiers:
        return None
    tier_index = min(range(len(tiers)), key=lambda index: abs(tiers[index] - float(value)))
    return tier_index + 1, len(tiers)


def substat_tier_label(stat_name, value):
    """Return the closest in-game roll tier, such as ``1档`` or ``8档``."""
    tier = substat_tier(stat_name, value)
    return f"{tier[0]}档" if tier else ""


def tier_emphasis(name, rank):
    """Use inclusive tails so a common roll stays neutral."""
    weights = _SUBSTAT_TIER_WEIGHTS[name]
    total = sum(weights)
    if rank == len(weights):
        return 2
    if sum(weights[rank - 1:]) <= .25 * total:
        return 1
    if rank == 1:
        return -2
    if sum(weights[:rank]) <= .50 * total:
        return -1
    return 0


def find_template_name(template_name):
    """Return a display name for an exact current or legacy template label."""
    return _catalog.find(template_name)


def resolve_template_name(template_name):
    """Resolve an exact option or migrate a legacy bare character name."""
    return _catalog.resolve(template_name)


def _selected_template(template_name):
    catalog = _catalog
    return catalog.options[catalog.resolve(template_name)][2]


def _main_name(name):
    if name.endswith("伤害加成") and name.removesuffix("伤害加成") in ELEMENT_NAMES:
        return "属性伤害加成"
    return name


def _entry_weight(index, name, cost, template):
    if index < 2:
        return float(template.get("main_props", {}).get(str(cost), {}).get(_main_name(name), 0.0))

    name = _SHORT_SKILL_NAMES.get(name, name)
    sub_weights = template.get("sub_props", {})
    if name in SKILL_WEIGHT_INDEX:
        generic_weight = float(sub_weights.get("技能伤害加成", 0.0))
        skill_weights = template.get("skill_weight", [0.0, 0.0, 0.0, 0.0])
        return generic_weight * float(skill_weights[SKILL_WEIGHT_INDEX[name]])
    return float(sub_weights.get(name, 0.0))


def _stat_hints(template, cost, main_rows, sub_rows):
    # The second main stat is fixed by COST, even when it earns no points.
    styles = ["main"] * len(main_rows)
    warning = ""
    if main_rows:
        name = main_rows[0].stat_name
        element = template.get("element")
        if element and name.removesuffix("伤害加成") in ELEMENT_NAMES and name != element + "伤害加成":
            warning = f"主词条无效 · 角色为{element}"
        elif name in MAX_MAINSTAT_VALUES[int(cost)][0] and not _entry_weight(0, name, cost, template):
            warning = f"主词条无效 · {name}"
        if warning:
            styles[0] = "invalid"

    if sub_rows:
        # Compare full rolls, since raw weights use different units for flat and % stats.
        maxima = sorted((value * _entry_weight(2, name, cost, template)
                         for name, value in MAX_SUBSTAT_VALUES.items()), reverse=True)
        cutoff = maxima[2]
        for row in sub_rows:
            weight = _entry_weight(2, row.stat_name, cost, template)
            maximum = weight * MAX_SUBSTAT_VALUES.get(row.stat_name, 0)
            styles.append("muted" if weight == 0 else "core" if maximum >= cutoff else "useful")
    return tuple(styles), warning


def _truncate_2(value):
    return math.trunc((value + 1e-12) * 100.0) / 100.0


def _max_main_value(cost, index, row):
    """Return the +25 value for this main-stat slot, or its observed value."""
    slots = MAX_MAINSTAT_VALUES.get(int(cost), ())
    if index >= len(slots):
        return row.value
    return slots[index].get(row.stat_name, row.value)


def _double_crit_fraction(existing_substats, remaining_slots):
    missing = len({"暴击", "暴击伤害"} - existing_substats)
    if missing == 0:
        return Fraction(1)
    if missing > remaining_slots:
        return Fraction(0)

    # All still-available types are equally likely and cannot repeat.
    available = len(MAX_SUBSTAT_VALUES) - len(existing_substats)
    qualifying = math.comb(available - missing, remaining_slots - missing)
    return Fraction(qualifying, math.comb(available, remaining_slots))


def format_double_crit_probability(sub_rows):
    chance = _double_crit_fraction({row.stat_name for row in sub_rows}, max(0, 5 - len(sub_rows)))
    percent = f"{float(chance):.2%}"
    return f"{percent} ({chance})" if chance.denominator > 1 else percent


def _potential_score_probability(candidates, remaining_slots, score_substat):
    if remaining_slots == 0:
        return 1.0

    cutoff = candidates[remaining_slots - 1][0]
    required, tied = [], []
    for maximum, name in candidates:
        if maximum < cutoff:
            break
        weights = _SUBSTAT_TIER_WEIGHTS[name]
        qualifying = sum(
            weight for tier, weight in zip(SUBSTAT_TIERS[name], weights, strict=True)
            if score_substat(name, tier) == maximum
        )
        probabilities = required if maximum > cutoff else tied
        probabilities.append(qualifying / sum(weights))

    # Every type above the cutoff must appear. Types at the cutoff may
    # substitute for one another, and each unordered set is equally likely.
    tied_slots = remaining_slots - len(required)
    tied_probability = math.fsum(math.prod(group) for group in combinations(tied, tied_slots))
    return math.prod(required) * tied_probability / math.comb(len(candidates), remaining_slots)


def format_target_probability(probability):
    # Match the precision of small adaptive cutoffs, including very rare goals.
    if 0 < probability < .01:
        return f"{probability * 100:.3g}%"
    return format_probability(probability)


def format_rare_probability(probability):
    if not 0 < probability < .01:
        return format_probability(probability)

    denominator = 1 / probability
    if denominator <= 1_000:
        return f"1/{math.floor(denominator + .5)}"

    thousands = math.floor(denominator / 1_000 + .5)
    if thousands < 10:
        return f"1/{thousands}千"
    ten_thousands = math.floor(denominator / 10_000 + .5)
    if ten_thousands < 10_000:
        return f"1/{ten_thousands}万"
    return f"1/{math.floor(denominator / 100_000_000 + .5)}亿"


def format_probability(probability):
    if 0 < probability < 0.00001:
        return "< 0.001%"
    if 0 < probability < 0.0001:
        return f"{probability:.3%}"
    return f"{probability:.2%}"


@lru_cache(maxsize=128)
def _remaining_distribution(options, slots, required=frozenset()):
    """Mass by extra hundredths. Excluded subsets stay in the denominator."""
    import numpy as np

    limit = sum(sorted((max(scores) for _, scores in options), reverse=True)[:slots])
    mass = np.zeros((slots + 1, limit + 1))
    mass[0, 0] = 1
    for index, (name, scores) in enumerate(options):
        weights = _SUBSTAT_TIER_WEIGHTS[name]
        total = sum(weights)
        # Descending order prevents selecting this type twice.
        # Zero-weight stats and truncated tiers often yield identical point values.
        combined = Counter()
        for points, weight in zip(scores, weights, strict=True):
            combined[points] += weight
        for count in range(min(index + 1, slots), 0, -1):
            if name in required:
                # Drop paths that skip this stat before adding the paths that take it.
                mass[count].fill(0)
            for points, weight in combined.items():
                mass[count, points:] += mass[count - 1, :limit + 1 - points] * (weight / total)
        if name in required:
            mass[0, 0] = 0
    distribution = mass[slots] / math.comb(len(options), slots)
    return distribution, float(distribution @ np.arange(len(distribution))) / 100


def _target_odds(names, slots, score_substat, needed):
    options = tuple(
        (name, tuple(round(score_substat(name, tier) * 100) for tier in SUBSTAT_TIERS[name]))
        for name in sorted(names)
    )
    mass, mean_gain = _remaining_distribution(options, slots)
    chance = 1.0 if needed <= 0 else min(1.0, float(mass[needed:].sum()))
    return chance, mean_gain


@dataclass(frozen=True)
class _Advice:
    text: str
    keep: bool | None = None
    close: bool = False
    threshold: float | None = None


def _direct(function, *args):
    return function(*args)


def _forecast(candidates, slots, score_substat, current, target, main_score, weights, solver, depth):
    if not slots:
        reached = current >= target
        return float(reached), current, _Advice("已调谐完 · " + ("达标" if reached else "未达标"))

    needed = round(target * 100) - round(current * 100)
    chance, mean_gain = _target_odds((name for _, name in candidates), slots, score_substat, needed)
    expected = round(current + mean_gain, 2)
    if needed <= 0:
        return chance, expected, _Advice("建议保留")
    if not chance:
        return chance, expected, _Advice("建议换胚子", False)
    if slots == 5:
        return chance, expected, _Advice("建议继续", True)

    if solver is None:
        return chance, expected, _Advice("")
    gap = round(target * 100) - round(main_score * 100)
    fresh, _ = _target_odds(SUBSTAT_TIERS, 5, score_substat, gap)
    if not fresh:
        return chance, expected, _Advice("请复核词条")
    rolls = {
        name: tuning.distribution([round(score_substat(name, v) * 100) for v in tiers],
                                  _SUBSTAT_TIER_WEIGHTS[name])
        for name, tiers in SUBSTAT_TIERS.items()
    }
    pool = tuple(sorted(rolls.values()))
    remaining = tuple(sorted(rolls[name] for _, name in candidates))
    if len(remaining) != len(pool) - (5 - slots):
        return chance, expected, _Advice("请复核词条")
    policy = solver(tuning.solve, pool, gap, weights, fresh, depth != "快速")
    if policy is None:
        return chance, expected, _Advice("策略计算中…")
    if remaining not in policy:
        return chance, expected, _Advice("策略计算失败")
    cutoff = policy[remaining]
    keep = needed <= cutoff.keep
    close = cutoff.definite_keep < needed <= cutoff.possible_keep
    action = "建议继续" if keep else "建议换胚子"
    if close:
        action = "可尝试" if keep else "建议止损"
    threshold = None
    if depth == "深入":
        threshold = solver(tuning.blank_threshold, pool, gap, weights, remaining, needed, chance)
    return chance, expected, _Advice(action, keep, close, threshold)


def _score_rows(template, cost, main_rows, sub_rows):
    try:
        maximum = float(template["score_max"][(1, 3, 4).index(int(cost))])
    except (KeyError, ValueError, IndexError, TypeError):
        return None
    if maximum <= 0:
        return None

    def score_substat(name, value):
        return _truncate_2(value * _entry_weight(2, name, cost, template) / maximum * SCORE_PER_ECHO)

    main_scores = tuple(
        _truncate_2(_max_main_value(cost, index, row)
                    * _entry_weight(index, row.stat_name, cost, template)
                    / maximum * SCORE_PER_ECHO)
        for index, row in enumerate(main_rows)
    )
    sub_scores = tuple(score_substat(row.stat_name, row.value) for row in sub_rows)
    row_scores = main_scores + sub_scores
    return row_scores, score_substat


@dataclass(frozen=True)
class ScorePreview:
    current_score: float
    row_scores: tuple[float, ...]
    row_styles: tuple[str, ...]
    main_warning: str


def preview_score(template_name, echo):
    """Never calculate a forecast for a provisional set of stats."""
    template = _selected_template(template_name)
    result = _score_rows(template, echo.cost, echo.main_rows, echo.sub_rows)
    if result is None:
        return None
    return ScorePreview(round(sum(result[0]), 2), result[0],
                        *_stat_hints(template, echo.cost, echo.main_rows, echo.sub_rows))


def current_points(template_name, echo):
    result = _score_rows(_selected_template(template_name), echo.cost, echo.main_rows, echo.sub_rows)
    return round(sum(result[0]), 2) if result is not None else None


def ranking_label(label):
    return label.removesuffix("（男漂）").removesuffix("（女漂）")


def rank_templates(echo):
    """Use one representative per Rover element and the best variant per role."""
    best = {}
    for label, (role, _, template) in _catalog.options.items():
        if role == "default":
            continue
        if ROLE_NOTES.get(role) == "女漂" and ranking_label(label) + "（男漂）" in _catalog.options:
            continue
        result = _score_rows(template, echo.cost, echo.main_rows, echo.sub_rows)
        if result is None:
            continue
        points = round(sum(result[0]), 2)
        if role not in best or points > best[role][1]:
            best[role] = (ranking_label(label), points)
    return sorted(best.values(), key=lambda item: (-item[1], item[0]))


@dataclass(frozen=True)
class NextRoll:
    name: str
    minimum: float
    maximum: float
    mean: float
    positive_probability: float
    target_probability: float
    median: float


def _roll_options(echo, score):
    existing = {row.stat_name for row in echo.sub_rows}
    return tuple((name, tuple(round(score(name, tier) * 100) for tier in tiers))
                 for name, tiers in SUBSTAT_TIERS.items() if name not in existing)


def double_crit_target_probability(template_name, echo, target):
    """Joint probability, since rolling crit changes the score distribution."""
    slots = 5 - len(echo.sub_rows)
    required = frozenset(("暴击", "暴击伤害")).difference(row.stat_name for row in echo.sub_rows)
    if slots < len(required):
        return 0.0
    result = _score_rows(_selected_template(template_name), echo.cost, echo.main_rows, echo.sub_rows)
    if result is None:
        return 0.0
    points, score = result
    needed = round(target * 100) - round(sum(points) * 100)
    if not slots:
        return float(needed <= 0)
    if needed <= 0:
        return float(_double_crit_fraction({row.stat_name for row in echo.sub_rows}, slots))
    mass, _ = _remaining_distribution(_roll_options(echo, score), slots, required)
    return min(1.0, float(mass[needed:].sum()))


def next_rolls(template_name, echo, target):
    """Conditional final success by next stat, averaging over its possible tiers."""
    slots = 5 - len(echo.sub_rows)
    if slots <= 0:
        return []
    result = _score_rows(_selected_template(template_name), echo.cost, echo.main_rows, echo.sub_rows)
    if result is None:
        return []
    points, score = result
    needed = round(target * 100) - round(sum(points) * 100)
    options = _roll_options(echo, score)
    rolls = []
    for index, (name, scores) in enumerate(options):
        weights = _SUBSTAT_TIER_WEIGHTS[name]
        total = sum(weights)
        mean = sum(n * w for n, w in zip(scores, weights)) / total / 100
        # Use the first in-game tier whose cumulative probability reaches 50%.
        median = next(n for n, cumulative in zip(scores, accumulate(weights)) if 2 * cumulative >= total) / 100
        positive = sum(w for n, w in zip(scores, weights) if n > 0) / total
        if slots == 1:
            chance = sum(w for n, w in zip(scores, weights) if n >= needed) / total
        elif needed <= min(scores):
            chance = 1.0
        else:
            rest = options[:index] + options[index + 1:]
            mass, _ = _remaining_distribution(rest, slots - 1)
            chance = sum(w * float(mass[max(0, needed - n):].sum())
                         for n, w in zip(scores, weights)) / total
        rolls.append(NextRoll(name, min(scores) / 100, max(scores) / 100, mean,
                              positive, min(chance, 1.0), median))
    return sorted(rolls, key=lambda roll: (-roll.mean, roll.name))


def best_next_roll(template_name, echo, target):
    """Rank the next stat by success odds, mean gain, then crit rate."""
    if echo.review:
        return None
    return max(next_rolls(template_name, echo, target), key=lambda roll: (
        round(roll.target_probability, 14), round(roll.mean, 12), roll.name == "暴击",
    ), default=None)


def calculate_echo_score(template_name, cost, main_rows, sub_rows, *, target=40,
                         weights=tuning.DEFAULT_WEIGHTS, solver=_direct, depth=tuning.DEFAULT_DEPTH):
    """Score OCR rows using XW-UID's per-entry truncation and 50-point scale."""
    template = _selected_template(template_name)
    result = _score_rows(template, cost, main_rows, sub_rows)
    if result is None:
        return None
    row_scores, score_substat = result
    existing_substats = {row.stat_name for row in sub_rows}
    remaining_slots = max(0, 5 - len(sub_rows))
    candidates = sorted(
        ((score_substat(name, value), name) for name, value in MAX_SUBSTAT_VALUES.items()
         if name not in existing_substats),
        reverse=True,
    )
    potential_score = round(
        sum(row_scores) + sum(points for points, _ in candidates[:remaining_slots]),
        2,
    )
    current = round(sum(row_scores), 2)
    styles, warning = _stat_hints(template, cost, main_rows, sub_rows)
    chance, expected, advice = _forecast(
        candidates, remaining_slots, score_substat, current, target,
        sum(row_scores[:len(main_rows)]), weights, solver if not warning else None, depth,
    )
    return EchoScoreResult(
        row_styles=styles, main_warning=warning,
        target=target, continue_tuning=advice.keep, target_probability=chance, expected_score=expected,
        close_call=advice.close, blank_threshold=advice.threshold,
        advice=warning or advice.text,
        cost=cost,
        row_scores=row_scores,
        current_score=current,
        potential_score=potential_score,
        double_crit_probability=float(_double_crit_fraction(existing_substats, remaining_slots)),
        potential_score_probability=_potential_score_probability(candidates, remaining_slots, score_substat),
    )
