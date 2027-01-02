# Adapted for wuwa-score from WutheringWavesUID (GPL-3.0-or-later). See NOTICE.md.
from typing import Literal
from pydantic import BaseModel


class Role(BaseModel):
    roleId: int
    level: int
    breach: int | None = None
    roleName: str
    roleIconUrl: str | None
    rolePicUrl: str | None
    starLevel: int
    attributeId: int
    attributeName: str | None
    weaponTypeId: int
    weaponTypeName: str | None
    acronym: str
    chainUnlockNum: int | None = None
    # mapRoleId: int | None


class Chain(BaseModel):
    name: str | None
    order: int
    description: str | None
    iconUrl: str | None
    unlocked: bool


class Weapon(BaseModel):
    weaponId: int
    weaponName: str
    weaponType: int
    weaponStarLevel: int
    weaponIcon: str | None
    weaponEffectName: str | None
    # effectDescription: Optional[str]


class WeaponData(BaseModel):
    weapon: Weapon
    level: int
    breach: int | None = None
    resonLevel: int | None


class PhantomProp(BaseModel):
    phantomPropId: int
    name: str
    phantomId: int
    quality: int
    cost: int
    iconUrl: str
    skillDescription: str | None


class FetterDetail(BaseModel):
    groupId: int
    name: str
    iconUrl: str | None = None
    num: int
    firstDescription: str | None = None
    secondDescription: str | None = None


class Props(BaseModel):
    attributeName: str
    iconUrl: str | None = None
    attributeValue: str


class EquipPhantom(BaseModel):
    phantomProp: PhantomProp
    cost: int
    quality: int
    level: int
    fetterDetail: FetterDetail
    mainProps: list[Props] | None = None
    subProps: list[Props] | None = None

    def get_props(self):
        props = []
        if self.mainProps:
            props.extend(self.mainProps)
        if self.subProps:
            props.extend(self.subProps)

        return props


class EquipPhantomData(BaseModel):
    cost: int
    equipPhantomList: list[EquipPhantom | None] | None | list[None] = None


class Skill(BaseModel):
    id: int
    type: str
    name: str
    description: str
    iconUrl: str


class SkillData(BaseModel):
    skill: Skill
    level: int


class RoleDetailData(BaseModel):
    role: Role
    level: int
    chainList: list[Chain]
    weaponData: WeaponData
    phantomData: EquipPhantomData | None = None
    skillList: list[SkillData]

    def get_chain_num(self):
        """获取命座数量"""
        num = 0
        for index, chain in enumerate(self.chainList):
            if chain.unlocked:
                num += 1
        return num

    def get_chain_name(self):
        n = self.get_chain_num()
        return f"{['零', '一', '二', '三', '四', '五', '六'][n]}链"

    def get_skill_level(
        self,
        skill_type: Literal["常态攻击", "共鸣技能", "共鸣解放", "变奏技能", "共鸣回路"],
    ):
        skill_level = 1
        _skill = next((skill for skill in self.skillList if skill.skill.type == skill_type), None)
        if _skill:
            skill_level = _skill.level - 1
        return skill_level

    def get_skill_list(self):
        sort = ["常态攻击", "共鸣技能", "共鸣回路", "共鸣解放", "变奏技能", "延奏技能", "谐度破坏"]
        return sorted(self.skillList, key=lambda x: sort.index(x.skill.type))
