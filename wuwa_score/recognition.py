"""Read the stat rows of a single Chinese Echo panel."""

from dataclasses import dataclass, field, replace
import re
from statistics import median
import unicodedata

from .scoring import MAX_MAINSTAT_VALUES, SUBSTAT_TIERS, template_for_equipped_names, template_for_role_id


RIGHT_HEADINGS = ("声骸技能", "声骸技能对策技", "合鸣效果")
LEFT_HEADINGS = ("声骸强化", "强化并调谐", "已完成全部调谐")
STAT_ALIASES = {
    "暴击率": "暴击",
    "治疗效果": "治疗效果加成",
    "普攻伤害加成": "普攻",
    "普通攻击伤害加成": "普攻",
    "重击伤害加成": "重击",
    "共鸣技能伤害加成": "共鸣技能",
    "共鸣解放伤害加成": "共鸣解放",
}
STAT_NAMES = set(SUBSTAT_TIERS).union(
    *(primary for primary, _ in MAX_MAINSTAT_VALUES.values())
)
STAT_LABEL_PREFIX = "+✦✧✶✷·•・●▪■Xx×@"
NUMBER = r"(?:\+?\d+(?:[.,]\d+)*%?|[.·。]\d{2,4})"
INLINE_STAT = re.compile(rf"(.+?)({NUMBER})$")
COST = re.compile(r"(?:COST|C0ST)[:：]?([134])?", re.IGNORECASE)
TRADITIONAL_TEXT = str.maketrans({
    "颶": "飓", "聲": "声", "強": "强", "並": "并", "調": "调", "諧": "谐", "鳴": "鸣",
    "裝": "装", "擊": "击", "撃": "击", "傷": "伤", "療": "疗", "禦": "御",
    "導": "导", "電": "电", "氣": "气", "熱": "热", "滅": "灭", "寧": "宁", "達": "达",
    "貝": "贝", "霽": "霁", "聖": "圣", "蘿": "萝", "爾": "尔", "維": "维",
    "愛": "爱", "彌": "弥", "鎖": "锁", "鑑": "鉴", "對": "对",
})


@dataclass(frozen=True)
class TextBox:
    text: str
    x: float
    y: float
    right: float
    height: float
    confidence: float = field(default=1.0, compare=False)

    @property
    def center_y(self):
        return self.y + self.height / 2


@dataclass(frozen=True)
class StatRow:
    stat_name: str
    value: float
    value_text: str


@dataclass(frozen=True)
class StatAnchor:
    left: float
    center_y: float
    label_right: float | None = None
    value_right: float | None = None
    value_left: float | None = None


@dataclass(frozen=True)
class Echo:
    cost: int
    main_rows: tuple[StatRow, ...]
    sub_rows: tuple[StatRow, ...]
    equipped_names: tuple[str, ...] = ()
    anchors: tuple[StatAnchor, ...] = ()
    title: TextBox | None = None
    stat_end: float | None = None
    context_role_id: str | None = None
    comparison_left: "Echo | None" = None
    comparison_pending: bool = False
    review: str = ""
    echo_name: str = ""
    set_name: str = ""
    confidences: tuple[float, ...] = field(default=(), compare=False, repr=False)
    conflicts: tuple[tuple[int, StatRow, float], ...] = field(default=(), compare=False, repr=False)

    equipped_slot: int | None = None

    @property
    def equipped_template(self):
        return template_for_equipped_names(self.equipped_names)

    @property
    def automatic_template(self):
        return template_for_role_id(self.context_role_id) or self.equipped_template


def clean(text):
    normalized = unicodedata.normalize("NFKC", text).translate(TRADITIONAL_TEXT)
    return "".join(normalized.split())


def normalize_echo_name(name):
    return name.translate(TRADITIONAL_TEXT).replace("・", "·").replace("梦魔·", "梦魇·")


def same_tuning_echo(previous, current):
    """Match a detail panel to its enhancement, including newly unlocked rolls."""
    if not previous.anchors or not current.anchors or previous.cost != current.cost:
        return False
    was_tuning = previous.anchors[0].left < .5
    tuning = current.anchors[0].left < .5
    if not (was_tuning or tuning) or len(previous.main_rows) != 2 or len(current.main_rows) != 2:
        return False

    def title(echo):
        text = echo.echo_name or (echo.title.text if echo.title else "")
        return clean(text).replace("弾", "弹").replace("彈", "弹").replace("・", "·")

    old_name, new_name = title(previous), title(current)
    if old_name and new_name and old_name != new_name:
        return False
    if previous.set_name and current.set_name and previous.set_name != current.set_name:
        return False
    if any(a.stat_name != b.stat_name or a.value > b.value
           for a, b in zip(previous.main_rows, current.main_rows)):
        return False
    if len(current.sub_rows) < len(previous.sub_rows):
        return False
    if any(a.stat_name != b.stat_name or a.value != b.value
           for a, b in zip(previous.sub_rows, current.sub_rows)):
        return False
    # A blank with the same main stats is common. Require a matching name.
    return bool(previous.sub_rows or (old_name and new_name))


def _stat_name(label, percent):
    # OCR can read the stat icons as a leading "+", "X" or "@".
    label = label.lstrip(STAT_LABEL_PREFIX)
    label = STAT_ALIASES.get(label, label)
    if label in ("攻击", "防御", "生命") and percent:
        label += "%"
    return label if label in STAT_NAMES else None


def _stat_row(label, number):
    name = _stat_name(label, number.endswith("%"))
    if name is None:
        return None
    if number.endswith("%") != (name not in ("攻击", "防御", "生命")):
        return None
    value = number.lstrip("+.·。").rstrip("%")
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+", value):
        value = value.replace(",", "")
    else:
        value = value.replace(",", ".")
    try:
        numeric = float(value)
    except ValueError:
        return None
    if not 0 < numeric <= 2280:
        return None
    return StatRow(name, numeric, number)


def _same_line(first, second):
    return abs(first.center_y - second.center_y) <= max(
        0.010, min(first.height, second.height) * 0.60
    )


def find_equipped_names(boxes):
    """Read badge candidates independently of the currently loaded weights."""
    names = []
    for box in boxes:
        if not box.text.endswith("装配中"):
            continue
        character = box.text.removesuffix("装配中").lstrip(STAT_LABEL_PREFIX)
        preceding = [
            other for other in boxes
            if other.x < box.x and -0.025 <= box.x - other.right <= 0.12
            and _same_line(other, box)
        ]
        for other in sorted(preceding, key=lambda item: item.right, reverse=True):
            names.append(other.text.lstrip(STAT_LABEL_PREFIX) + character)
        if character:
            names.append(character)
    return tuple(names)


def _rows(boxes):
    values = [box for box in boxes if re.fullmatch(NUMBER, box.text)]
    column = median(box.right for box in values) if values else None
    rows = []
    for box in sorted(boxes, key=lambda item: item.center_y):
        combined = INLINE_STAT.fullmatch(box.text)
        if combined and (row := _stat_row(*combined.groups())):
            rows.append((box, row, None, box.right))
            continue
        if not _stat_name(box.text, False) and not _stat_name(box.text, True):
            continue
        matches = [
            value for value in values
            if value.x >= box.right - 0.03 and _same_line(box, value)
        ]
        if matches:
            # The numbers in the panel share a right-aligned column. Prefer
            # that column over a stray numeric box farther to the right.
            value = min(matches, key=lambda item: (abs(item.right - column), -item.right))
            values.remove(value)
            row = _stat_row(box.text, value.text)
            box = replace(box, confidence=min(box.confidence, value.confidence))
        else:
            value = None
            row = None
        rows.append((box, row, box.right, value.right if value is not None else None))
    return rows


def _infer_cost(boxes, primary, fixed):
    compatible = {
        cost: (main_values[primary.stat_name], fixed_values[fixed.stat_name])
        for cost, (main_values, fixed_values) in MAX_MAINSTAT_VALUES.items()
        if primary.stat_name in main_values and fixed.stat_name in fixed_values
    }
    for box in boxes:
        match = COST.fullmatch(box.text)
        if not match:
            continue
        value = match[1]
        if value is None:
            digits = [
                other for other in boxes
                if other.text in ("1", "3", "4")
                and -0.03 <= other.x - box.right <= 0.28
                and _same_line(box, other)
            ]
            if digits:
                value = min(digits, key=lambda other: abs(other.x - box.right)).text
        if value is not None and int(value) in compatible:
            return int(value)

    # Both main stats scale with enhancement level. Comparing their
    # proportions distinguishes 3 COST from 4 COST on an unlevelled Echo.
    candidates = []
    for cost, (main_max, fixed_max) in compatible.items():
        fixed_ratio = fixed.value / fixed_max
        if 0.19 <= fixed_ratio <= 1.01 and abs(primary.value / main_max - fixed_ratio) <= 0.025:
            candidates.append(cost)
    if len(candidates) == 1:
        return candidates[0]
    return None


def stat_region(boxes, *, tuning):
    headings = LEFT_HEADINGS if tuning else RIGHT_HEADINGS
    markers = [box for box in boxes if box.text.replace(":", "") in headings]
    if not markers:
        return None
    return 0.17, 0.57 if tuning else min(box.y for box in markers)


def missing_stat_lines(boxes, region, reference):
    top, bottom = region
    pairs = _rows([box for box in boxes if top <= box.center_y < bottom])
    return [(index, anchor)
            for index, anchor in enumerate(reference.anchors)
            if not any(abs(box.center_y - anchor.center_y) < 0.016 and row is not None
                       and (index < 2 or row.value in SUBSTAT_TIERS.get(row.stat_name, ()))
                       for box, row, _, _ in pairs)]


def find_echo(boxes, *, tuning, region=None):
    region = region or stat_region(boxes, tuning=tuning)
    if region is None:
        return None
    top, bottom = region
    pairs = _rows([box for box in boxes if top <= box.center_y < bottom])
    if not 2 <= len(pairs) <= 7 or any(row is None for _, row, _, _ in pairs):
        return None
    primary, fixed, *sub_rows = [row for _, row, _, _ in pairs]
    if any(row.value not in SUBSTAT_TIERS.get(row.stat_name, ()) for row in sub_rows):
        return None
    if len({row.stat_name for row in sub_rows}) != len(sub_rows):
        return None
    if len(pairs) > 2:
        # A missed line between two stat rows would inflate the potential score.
        centers = [box.center_y for box, _, _, _ in pairs]
        if any(second - first > 0.065 for first, second in zip(centers, centers[1:])):
            return None
    # An orphaned value below the last named row is not an unused tuning slot.
    column = median(pair[3] for pair in pairs)
    last = pairs[-1][0].center_y
    if any(last + .016 < box.center_y < min(bottom, last + .065)
           and abs(box.right - column) < .025 and re.fullmatch(NUMBER, box.text)
           for box in boxes):
        return None
    cost_boxes = [box for box in boxes if box.center_y < pairs[0][0].center_y]
    cost = _infer_cost(cost_boxes, primary, fixed)
    if cost is None:
        return None
    anchors = tuple(
        StatAnchor(box.x, box.center_y, label_right, value_right,
                   next((v.x for v in boxes if v.text == row.value_text and v.right == value_right
                         and _same_line(box, v)), None))
        for box, row, label_right, value_right in pairs)
    title = next((box for box in sorted(cost_boxes, key=lambda item: item.y)
                  if 0.09 <= box.center_y <= 0.17 and abs(box.x - anchors[0].left) <= 0.12
                  and re.fullmatch(r"[\u3400-\u9fff]{2,16}", box.text)
                  and box.text not in LEFT_HEADINGS + RIGHT_HEADINGS), None)
    return Echo(cost, (primary, fixed), tuple(sub_rows), anchors=anchors, title=title, stat_end=bottom,
                confidences=tuple(box.confidence for box, *_ in pairs))
