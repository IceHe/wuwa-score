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
