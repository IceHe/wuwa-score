"""Convert recognized Echo stats to the pinned WWUID model in the calculator process."""
from collections import Counter
from copy import deepcopy

from .damage import Result
from .wwuid.utils.api.model import RoleDetailData
from .wwuid.utils.api.model_other import EnemyDetailData
from .wwuid.utils.ascension.char import char_id_data
from .wwuid.utils.ascension.weapon import weapon_id_data
from .wwuid.utils.calc import WuWaCalc
from .wwuid.utils.damage.register_char import register_char
from .wwuid.utils.damage.register_echo import register_echo
from .wwuid.utils.damage.register_sonata import register_sonata
from .wwuid.utils.damage.register_weapon import register_weapon
from .wwuid.utils.map.damage.register import DETAILS
from .wwuid.utils.resource.constant import ATTRIBUTE_ID_MAP, WEAPON_TYPE_ID_MAP

register_weapon()
register_echo()
register_sonata()
register_char()


def _props(stats):
    return [dict(attributeName=name, attributeValue=value) for name, value in stats]


def _model(request):
    char, weapon = char_id_data[request.role], weapon_id_data[request.weapon]
    counts = Counter(piece[3] for piece in request.pieces)
    echoes = []
    for key, name, cost, group_id, group, main, subs in request.pieces:
        echoes.append(dict(
            phantomProp=dict(phantomPropId=key, name=name, phantomId=key, quality=5, cost=cost,
                             iconUrl="", skillDescription=""),
            cost=cost, quality=5, level=25,
            fetterDetail=dict(groupId=group_id, name=group, num=counts[group_id]),
            mainProps=_props(main), subProps=_props(subs)))
    return RoleDetailData(
        role=dict(roleId=int(request.role), roleName=char["name"], level=90, breach=6,
                  roleIconUrl="", rolePicUrl="", acronym="", starLevel=char["starLevel"],
                  attributeId=char["attributeId"], attributeName=ATTRIBUTE_ID_MAP[char["attributeId"]],
                  weaponTypeId=char["weaponTypeId"], weaponTypeName=WEAPON_TYPE_ID_MAP[char["weaponTypeId"]],
                  chainUnlockNum=request.chain),
        level=90,
        chainList=[dict(name="", order=i, description="", iconUrl="", unlocked=i <= request.chain)
                   for i in range(1, 7)],
        weaponData=dict(weapon=dict(weaponId=int(request.weapon), weaponName=weapon["name"],
                                   weaponType=weapon["type"], weaponStarLevel=weapon["starLevel"],
                                   weaponIcon="", weaponEffectName=weapon["effectName"]),
                        level=90, breach=6, resonLevel=request.rank),
        phantomData=dict(cost=sum(e["cost"] for e in echoes), equipPhantomList=echoes),
        skillList=[dict(skill=dict(id=i, type=t, name=t, description="", iconUrl=""), level=10)
                   for i, t in enumerate(("常态攻击", "共鸣技能", "共鸣回路", "共鸣解放", "变奏技能"), 1)])


def run(request):
    role = _model(request)
    calc = WuWaCalc(role, EnemyDetailData())
    calc.phantom_pre = calc.prepare_phantom()
    calc.phantom_card = calc.enhance_summation_phantom_value(calc.phantom_pre)
    calc.role_card = calc.enhance_summation_card_value(calc.phantom_card)
    base = calc.card_sort_map_to_attribute(calc.role_card)
    results = []
    for entry in DETAILS[request.role]:
        attr = deepcopy(base)
        crit, expected = entry["func"](attr, role)
        if expected and expected != "0":
            results.append(Result(entry["title"], crit or "—", expected, attr.group_mode))
    return results
