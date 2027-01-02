"""Lightweight loadout validation. The calculator is imported only by the worker."""
from dataclasses import dataclass
from functools import lru_cache
import json
from pathlib import Path
import re

from .recognition import normalize_echo_name


@lru_cache(maxsize=1)
def catalog():
    return json.loads(Path(__file__).with_name("wwuid").joinpath("catalog.json").read_bytes())


@lru_cache(maxsize=100)
def weapon_options(role):
    db = catalog()
    if role not in db["roles"]:
        return ()
    name, kind = db["roles"][role]
    preferred = db["signature"].get("风主" if name == "漂泊者·气动" else name)
    standard = str(21000015 + 10000 * kind)
    choices = [(key, label, stars) for key, (label, group, stars) in db["weapons"].items() if group == kind]
    choices.sort(key=lambda item: (item[1] != preferred, item[0] != standard, -item[2], -int(item[0])))
    return tuple((key, label) for key, label, _ in choices)


@dataclass(frozen=True)
class Settings:
    weapon: str = ""
    rank: int = 1
    chain: int = 0
    selection: str = ""

    @classmethod
    def restore(cls, record):
        if not isinstance(record, dict):
            return cls()

        def number(key, low, high):
            value = record.get(key)
            return value if type(value) is int and low <= value <= high else low

        return cls(str(record.get("weapon", "")), number("rank", 1, 5), number("chain", 0, 6),
                   str(record.get("selection", "")))


@dataclass(frozen=True)
class Request:
    role: str
    weapon: str
    rank: int
    chain: int
    pieces: tuple


def _prop(text):
    name, value = text.rsplit(" ", 1)
    if name in ("普攻", "重击", "共鸣技能", "共鸣解放"):
        name += "伤害加成"
    value = value.lstrip("+.·。")
    if re.fullmatch(r"\d{1,3}(,\d{3})+", value):
        value = value.replace(",", "")
    value = value.replace(",", ".")
    if not re.fullmatch(r"\d+(?:\.\d+)?%?", value):
        raise ValueError("Invalid stat")
    return name.rstrip("%"), value


@lru_cache(maxsize=1)
def _echo_index():
    return {(label.replace("·", ""), cost, int(group)): (int(key), label)
            for key, (label, cost, sets) in catalog()["echoes"].items() for group in sets}


@lru_cache(maxsize=512)
def resolve_echo_name(name, cost, group):
    """Correct a single OCR substitution only with independent set and COST evidence."""
    name = normalize_echo_name(name)
    text = name.replace("·", "")
    if not group or len(text) < 4:
        return name
    try:
        group_id = catalog()["sets"].get(group)
        index = _echo_index()
    except (OSError, ValueError):
        return name
    if not group_id or (text, cost, group_id) in index:
        return name
    candidates = set()
    for (label, _, _), (_, canonical) in index.items():
        # Never reinterpret a real Echo to compensate for an incompatible set.
        if label == text:
            return name
        if len(label) == len(text) and sum(a != b for a, b in zip(label, text)) == 1:
            candidates.add(canonical)
    if len(candidates) == 1:
        candidate = candidates.pop()
        if (candidate.replace("·", ""), cost, group_id) in index:
            return candidate
    return name


def same_stats(previous, item):
    """Scoring adjustments and OCR number formatting do not change an Echo."""
    if previous.get("cost") != item["cost"]:
        return False

    def signature(piece):
        for text in (piece["main"], *piece["stats"]):
            name, value = _prop(text)
            yield name, float(value.rstrip("%")), value.endswith("%")

    try:
        return tuple(signature(previous)) == tuple(signature(item))
    except (ValueError, AttributeError, TypeError):
        return False


def restore_details(item):
    """Recover only unambiguous information from pre-damage archives."""
    item["name"] = resolve_echo_name(item["name"], item["cost"], item.get("set"))
    if not item.get("secondary") and len(item["stats"]) == 5:
        # Five unlocked substats guarantee level 25.
        from .scoring import MAX_MAINSTAT_VALUES
        name, value = next(iter(MAX_MAINSTAT_VALUES[item["cost"]][1].items()))
        item["secondary"] = f"{name} {value:g}"
    if not item.get("set") and item["name"]:
        try:
            db = catalog()
        except (OSError, ValueError):
            return
        groups = [name for name, group in db["sets"].items()
                  if (item["name"].replace("·", ""), item["cost"], group) in _echo_index()]
        if len(groups) == 1:
            item["set"] = groups[0]


def _piece(item, primary):
    db = catalog()
    group = item["set"]
    name = resolve_echo_name(item["name"], item["cost"], group).replace("·", "")
    group_id = db["sets"][group]
    cost = item["cost"]
    index = _echo_index()
    if primary:
        key, label = index[name, cost, group_id]
    else:
        # Only the first slot supplies the active skill. OCR may misread other names.
        key, label = index.get((name, cost, group_id), (0, ""))
    main = (_prop(item["main"]), _prop(item["secondary"]))
    return key, label, cost, group_id, group, main, tuple(map(_prop, item["stats"]))


def prepare(data):
    options = weapon_options(data.role)
    if not options:
        return None, "当前角色暂无伤害数据" if data.role else "等待识别角色"
    pieces, pending, missing = [], [], set()
    mismatch = ""
    for i in range(5):
        try:
            pieces.append(_piece(data.slots[i], primary=i == 0))
        except (KeyError, TypeError, AttributeError, ValueError) as exc:
            pending.append(str(i + 1))
            item = data.slots.get(i, {})
            if isinstance(exc, KeyError) and isinstance(exc.args[0], tuple):
                mismatch = "首位声骸名称与套装或 COST 不匹配"
            elif isinstance(item.get("set"), str) and item["set"] and item["set"] not in catalog()["sets"]:
                mismatch = "套装名称未匹配"
            elif isinstance(exc, ValueError):
                mismatch = "词条数值无法解析"
            if item:
                for key, label in (("name", "名称"), ("set", "套装"), ("secondary", "第二主词条")):
                    if not item.get(key) and (key != "name" or i == 0):
                        missing.add(label)
    if pending:
        reason = "缺少" + "、".join(sorted(missing)) if missing else mismatch or "请点开声骸详情"
        return None, "待补录槽位 " + "、".join(pending) + "  ·  " + reason
    if sum(p[2] for p in pieces) > 12:
        return None, "COST 超限，请核对槽位"
    settings = data.damage
    weapon = settings.weapon if settings.weapon in dict(options) else options[0][0]
    return Request(data.role, weapon, settings.rank, settings.chain, tuple(pieces)), ""


@dataclass(frozen=True)
class Result:
    title: str
    crit: str
    expected: str
    team: bool

    @property
    def kind(self):
        return "配队" if self.team else "治疗" if "治疗" in self.title else "单人"

    @property
    def key(self):
        return ("team:" if self.team else "solo:") + self.title


def calculate(request):
    from .damage_engine import run
    return run(request)
