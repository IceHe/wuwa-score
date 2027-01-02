# wuwa-score 技术说明

日常安装与使用见 [项目首页](../README.md)。

## 安装脚本与运行环境

`启动.cmd` 转调 `start.cmd`，两者与软件重启共用 `scripts/run.cmd`。启动时通过 `scripts/check_dependencies.py` 在本地核对 Python、Tk、依赖版本、条件依赖及关键模块。缺少环境、检查失败或存在更新标记时，通过 `install.cmd` 调用 Windows PowerShell 运行 `scripts/install.ps1`，成功复检后才清除标记并启动。脚本以自身所在 `scripts` 目录的上一级作为项目根目录，可以从任意工作目录调用。

脚本优先复用可用的 `.venv`。全新安装时从 Python 官网下载 64 位 Python 3.14，核验 SHA-256 后解压到项目的 `.runtime`，再创建 `.venv` 并安装依赖。现有虚拟环境无法使用时，脚本会先保留副本，再新建环境。脚本也会处理与新版 OCR 包共用模块目录的旧版 PP-OCRv5 依赖。

安装时会检查 OpenCV 和 OpenVINO 能否加载。如果检查触发 Visual C++ 运行库的补装，脚本会下载并验证微软安装程序的签名，再请求管理员授权。最后验证 Tk 图形界面依赖并运行一次本地 OCR 自检。

## 截图与识别

实时输入来自 Windows 可见桌面像素。OCR 使用依赖包自带的 PP-OCRv6 small 模型。切到其他应用时暂停取图，窗口保留最近的结果。回到鸣潮后恢复识别，离开声骸页面时清空分数。画面上的评分浮层支持鼠标点击穿透。

CPU 识别使用 OpenVINO。GPU 识别使用 ONNX Runtime 的 DirectML 执行提供程序，要求显卡和驱动支持 DirectX 12。启动时只枚举硬件 GPU。首次启用「优先使用 GPU」（包括恢复已保存的勾选状态）时才加载并测试检测和识别模型，同一会话再次启用时复用模型。加载或推理失败时会切回 CPU 并置灰选项。 [DirectML 硬件要求](https://onnxruntime.ai/docs/execution-providers/DirectML-ExecutionProvider.html#requirements)

可以在项目目录使用游戏客户区的完整截图验证识别和评分。

```powershell
.\.venv\Scripts\python.exe main.py --image 'E:\截图\声骸.png'
.\.venv\Scripts\python.exe main.py --image 'E:\截图\声骸.png' --template '嘉贝莉娜-通用'
.\.venv\Scripts\python.exe main.py --image 'E:\截图\声骸.png' --target 42 --json
```

截图模式默认使用 CPU。参数 --json 将分析结果作为单个 JSON 对象写入标准输出，模型日志写入标准错误。概率字段取值 0–1。截图模式使用默认策略，顶层 strategy 为策略名，score.continue_tuning 为是否继续，已达标或调谐完等无需决策的情况返回 null。原 threshold、threshold_mode、threshold_percent 字段已移除。current 表示单件或双栏右侧，left 和 difference 在左侧识别成功时提供。comparison_pending 为真时左侧暂未识别。ranking、next_rolls 和 double_crit_target_probability 分别对应角色排行、下一条调谐预测和双暴且达标的概率。输出不含截图和账号信息。

可选的真实模型检查使用合成的 1080p 双栏面板，无需启动游戏。以下两条命令分别检查 CPU 和 DirectML，后者要求本机支持 GPU 推理。

```powershell
.\.venv\Scripts\python.exe -m unittest tests.SmokeOcr.SmokeOcr.test_openvino
.\.venv\Scripts\python.exe -m unittest tests.SmokeOcr.SmokeOcr.test_directml
```

声骸识别的快速路径、暂估与复核、回放基准和故障排查见 [OCR 实现与复测](ocr.md)。

## 扫描恢复与唤取缓存

`wuwa_score/scanner.py` 负责后台扫描、切换判定和状态通知。正常扫描间隔为 150 毫秒，声骸评分或已确认的唤取余额稳定 3 秒后调整至 300 毫秒，10 秒后调整至 500 毫秒。检测到变化后恢复正常频率，首次切卡以 80 毫秒间隔检查选框。确认切换后短时加快扫描，连续切卡时可缩短到 40 毫秒检查选框。游戏不在前台时每 900 毫秒检查一次。DirectML 推理异常时优先切回 CPU。扫描或模型加载异常时清空显示，按 1、2、4、8 秒间隔重建扫描会话，后续最多等待 8 秒，单次会话持续 30 秒后重置退避时间，退出时可中断等待。

游戏客户区完全位于主屏时只截取主屏，跨屏或位于副屏时保留虚拟桌面坐标。双栏左侧无法识别时单独裁切右侧，左侧内容恢复后重新识别。持续缺行时隐藏旧分数，面板仍在时保留完整行数用于校验。

`ConveneReader` 对同一账号的每个字段分别确认两次连续 OCR 读数。当前卡池三项余额均确认后，若模型和标题、卡池、特征码、余额区域的像素签名未变，可复用结果最多 5 秒。复用结果不计作新的确认。账号记录的 `updated` 字典按字段保存 Unix 秒时间戳，持续确认的相同余额每分钟刷新一次。恢复时跳过无时间记录或已满 24 小时的数据。

## 评分与概率

评分公式沿用 `ok-wuthering-waves`。装配角色匹配参考 `slim` 分支的声骸评分插件 0.3.13。识别到「共鸣者名称＋装配中」时按角色选择模板。同一角色有多套时选最后一套，从详情进入强化页时沿用这次匹配。

共鸣者声骸页会识别右侧选中头像，连续两帧确认后把角色用于从该页打开的已装配槽位。单件详情里的装配标记优先，背包和替换列表会清除槽位上下文。角色模型头部可辅助核对本次运行中已经确认过的角色。

选择「自动匹配」时，依次使用装配角色、选中头像、当前合鸣套装的临时模板和「角色-通用」。套装候选按套装效果和角色机制排序，共用套装优先使用与当前主词条兼容的候选，候选存放在 wuwa_score/sonata.py。匹配方式和上次手动指定的模板保存在 `cache/score-preferences.json`。实时模式的 `--template` 可为本次启动手动指定模板。

主词条按 +25 的数值计分。理论最高分保留已调谐词条及其档位，用尚未出现的词条类型按各自最高档得分补齐剩余位置。

- **双暴概率**按剩余词条类型等概率、不重复抽取，计算五星声骸开满五条副词条后同时拥有暴击和暴击伤害的概率。介于 0 和 100% 之间时，以约分后的精确分数显示。 [库洛调谐概率公示](https://sdk-prod-cdn-aws.kurogame-service.com/pro/agreement/common/language_ko/product_info.pdf#page=3)
- **理论最高分概率**使用库洛公示的数值档位概率，计入所有能达到理论最高分的词条类型组合和数值档位。低于 1% 的非零概率显示为 1/N，N 取概率倒数，分母超过 1000 时以千、万或亿为单位四舍五入。 [库洛词条档位概率表](https://sdk-prod-cdn-aws.kurogame-service.com/pro/agreement/common/language_ko/product_info.pdf#page=5)

## 模板维护

更新脚本从 XutheringWavesUID-Resources 的 `main` 分支读取全量角色和各形态的权重及条件，资源缓存位于 `cache\xwuid-score-resources`。生成的 `wuwa_score/templates.json` 记录上游提交号和提交时间。 [上游资源仓库](https://cnb.cool/loping151/XutheringWavesUID-Resources) · [模板快照](../wuwa_score/templates.json)

在项目目录运行以下命令。第一条查看新增、更新和移除的模板，第二条生成新的模板快照。

```powershell
.\.venv\Scripts\python.exe scripts\update_xwuid_echo_templates.py --check
.\.venv\Scripts\python.exe scripts\update_xwuid_echo_templates.py
```

如果本机已有上游资源检出，可以在命令末尾加 `--no-fetch <资源目录>`。直接运行模板脚本会更新仓库中的模板快照。通过窗口更新的权重保存在 `cache/live-templates.json`，也会立即刷新评分窗口。程序更新会保留此文件。当缓存的上游提交时间晚于内置快照时使用缓存，否则使用内置快照。旧版缓存可通过「更新角色评分模板」补齐提交时间。

头像匹配使用 XW-UID 资源仓库中 `resource/avatar/role_head_*.png` 的局部纹理特征。资源缓存更新后，可运行 `.venv/Scripts/python.exe scripts/build_echo_portrait_fingerprints.py` 重新生成匹配数据。文件内记录了来源提交号。

## 程序更新

在项目目录可执行与窗口按钮相同的两种更新。

```powershell
.\.venv\Scripts\python.exe -m scripts.update_program program
.\.venv\Scripts\python.exe -m scripts.update_program templates
```

Git 检出沿当前分支的上游快进更新。发布包和源码压缩包都按提交更新至 `main`，通过 GitHub API 比较当前提交并下载指定 SHA 的压缩包。旧发布包缺少 SHA 时按标签比较。发布包版本号后的 `+N` 表示从安装标签到当前提交的距离。程序更新保留现有 Python 环境和本地权重。安装脚本或依赖清单有变化时，下次通过 `start.cmd` 启动会先运行安装脚本。

缺少 Git 时，窗口在获得用户确认后安装官方 MinGit，并核验 SHA-256。命令行可显式追加 `--install-git`。便携版安装在项目的 `.runtime` 中。

## 发布 Windows ZIP

发布需要手动启动。先把要发布的提交推送到 `main`，再在 GitHub 的「Actions」中打开「Publish Windows ZIP」，点击「Run workflow」，选择 `main` 后确认运行。也可用 GitHub CLI 启动。

```powershell
gh workflow run release.yml --ref main
```

工作流在开始时按北京时间生成日历版本号，月份和日期补零。当天首版只用日期，例如 `2026.11.26`。同日后续版本从 `.1` 开始，在已有标签的最大序号上加一。旧格式的 `.0` 标签同样计为当天首版。次日首版只用新日期，例如 `2026.11.27`。每次只执行一个发布任务，避免取到相同的版本号。

打包前，工作流会校验内置权重和条件是否与上游一致。如果有差异，先运行模板更新脚本，提交并推送生成的快照，再重新启动发布。

工作流为所选提交创建标签（如 `v2026.11.26`），并在 Release 的「Assets」下附上 `wuwa-score-v2026.11.26-windows-x64.zip`。推送代码或标签均不会触发发布。目标电脑解压后双击 `启动.cmd` 或 `start.cmd`，首次启动自动联网安装依赖。

## 调谐策略测算

参考 [echo-policy 的强化模型](https://github.com/2-07665/echo-policy/blob/main/docs/guide.md) 和 [声骸策略工坊](https://github.com/2-07665/ww-echo-policy-calculator)，按本项目的评分和档位概率求解。每个胚子最多开五条，失败分解，成品按升满计。目标是最小化每件成品消耗的胚子、调谐器和特级密音筒的加权平均成本。权重是相对偏好，不代表实际掉率或库存。

每次调谐扣除分解返还后消耗 7 个调谐器。五步净经验依次为 1500、3000、5500、10000、16500，每 5000 经验折算为一个特级密音筒。保留成品时补回 15 个调谐器和 106500 经验，这项固定成本不影响策略。

给定达标奖励，从第五条向前递推。放弃的增量价值为零，继续的价值为下一状态最优价值的期望减去本步净成本。迭代调整奖励，直到新胚子首步的价值抵消胚子成本。每步只保留正收益的继续路径。已投入的资源不重复计入。建议继续只适用于下一步。

分差以 0.01 分为单位。相同得分分布的词条合并计算，保留数量和不重复抽取规则。固定剩余类型后，继续价值随分差增大而下降，因此缓存只保存每种组合值得继续的最大分差。界面后台单线程求解，按档位得分分布、目标与主词条分差、资源权重复用策略，快速切换只等待最新请求。

运行 `.\.venv\Scripts\python.exe -m scripts.benchmark_tuning --suite` 枚举 36 组模板、目标和 COST，比较旧版概率门槛和各预设。脚本检查概率守恒、全开达标率和每种预设相对旧版的加权成本。单独测算可用 `--template 通用 --target 35` 替换 `--suite`。
