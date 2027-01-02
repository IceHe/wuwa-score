# 版权与第三方许可

## wuwa-score

Copyright © 2026 IceHe and wuwa-score contributors.

本项目程序代码按 GNU Affero General Public License v3.0（AGPL-3.0）发布。 [许可证全文](LICENSE.txt)

## OKWW

声骸评分代码由 OKWW 声骸评分插件移植并改编，实时识别参考了 OKWW 的实现。OKWW 由 ok-oldking 和社区贡献者维护，代码采用 AGPL-3.0。评分代码中的移植说明记录了来源提交。 [OKWW](https://github.com/ok-oldking/ok-wuthering-waves) · [OKWW 许可证](https://github.com/ok-oldking/ok-wuthering-waves/blob/master/LICENSE.txt) · [移植说明](wuwa_score/scoring.py)

## XW-UID

XutheringWavesUID 由 Loping151、tyql688 及其他贡献者维护。主仓库的项目元数据声明代码采用 GPL-3.0-or-later。AGPLv3 第 13 节允许与 GPLv3 代码组合，两部分各自适用原有条款。 [XW-UID 项目许可声明](https://github.com/Loping151/XutheringWavesUID/blob/main/pyproject.toml) · [GPLv3 许可证](https://github.com/Loping151/XutheringWavesUID/blob/main/LICENSE) · [AGPLv3 第 13 节](https://www.gnu.org/licenses/agpl-3.0.html#section13)

`wuwa_score/templates.json` 由独立的 XW-UID 资源仓库中的角色权重与条件文件生成，快照内记录了资源仓库的地址和提交号。该资源提交未附独立许可证，权重数据的具体分发许可需另向资源权利人确认。 [XW-UID 资源仓库](https://cnb.cool/loping151/XutheringWavesUID-Resources) · [模板快照](wuwa_score/templates.json)

`wuwa_score/echo_portrait_fingerprints.npz` 由同一资源仓库的 `role_head_*.png` 提取局部纹理特征生成，用于识别选中的共鸣者。数据文件记录来源提交号。 [生成脚本](scripts/build_echo_portrait_fingerprints.py)

## WutheringWavesUID 3.0

整套识别的伤害模拟采用 MoonShadow1976、tyql688 及 WutheringWavesUID 贡献者的 [WutheringWavesUID 源码与数据](https://github.com/MoonShadow1976/WutheringWavesUID/tree/982e42a36205a20d32f7d2e4e1ae78e55defa08e)。上游代码按 GPL-3.0-or-later 授权，许可全文见 [wuwa_score/wwuid/LICENSE.txt](wuwa_score/wwuid/LICENSE.txt)。上游 README 提示仅供学习、请勿商用。游戏名称和数据等内容的权利归相关权利人所有。

2027-01-02，wuwa-score 贡献者将计算子集适配为本地模块，移除 Bot 集成，精简数据模型和等级表，改用静态模块注册、标准库日志、JSON 和受限算术求值。可在源码目录使用 `python scripts/import_damage_engine.py <上游固定版本检出目录>` 重新生成该子集。原项目的声骸评分模板仍来自 XW-UID。

2027-01-03，wuwa-score 贡献者按小维面板结果调整了两个角色的本地模拟。景燃三链起，万鬼同葬本次伤害使用阴阳交错的攻击加成。清宵新增满心识弦剑条目，清邪剑诀对巨阙灭迹的加成计入目标易伤。重新导入上游代码会覆盖这两处本地调整，可通过 `tests/TestDamage.py` 核对。
