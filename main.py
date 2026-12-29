"""Run wuwa-score directly from its source directory."""

import argparse
from contextlib import redirect_stdout
from dataclasses import asdict
import json
from pathlib import Path
import sys

from wuwa_score.preferences import parse_goals
from wuwa_score.scoring import (
    double_crit_target_probability, next_rolls, rank_templates,
    calculate_echo_score, default_template, format_probability, format_target_probability, format_template_label,
    substat_tier_label, template_names,
)


def _panel_report(echo, score):
    return {
        "score": asdict(score),
        "main": [asdict(row) for row in echo.main_rows],
        "sub": [asdict(row) for row in echo.sub_rows],
    }


def image_report(echo, template=None, *, target=40, threshold=None, detailed=True):
    matched = echo.equipped_template if template is None else None
    name = template or matched or default_template()
    label = format_template_label(name, automatic=matched is not None, user_specified=template is not None)

    def evaluate(item):
        return calculate_echo_score(name, item.cost, item.main_rows, item.sub_rows,
                                    target=target, threshold=threshold)

    score = evaluate(echo)
    report = dict(template=name, label=label, threshold=score.threshold_percent,
                  threshold_mode="auto" if threshold is None else "fixed", current=_panel_report(echo, score),
                  comparison_pending=echo.comparison_pending)
    if echo.comparison_left:
        left = evaluate(echo.comparison_left)
        report["left"] = _panel_report(echo.comparison_left, left)
        report["difference"] = round(score.current_score - left.current_score, 2)
    if detailed:
        report["ranking"] = [dict(template=t, points=p) for t, p in rank_templates(echo)]
        report["next_rolls"] = [asdict(roll) for roll in next_rolls(name, echo, target)]
        report["double_crit_target_probability"] = double_crit_target_probability(name, echo, target)
    return report


def score_image(path, template, *, target=40, threshold=None, json_output=False):
    # Keep third-party startup messages out of machine-readable stdout.
    with redirect_stdout(sys.stderr):
        from PIL import Image
        from wuwa_score.ocr import EchoReader

        with Image.open(path) as image:
            echo = EchoReader().read(image)
    if echo is None:
        print("未识别到完整的声骸面板。", file=sys.stderr)
        return 1
    report = image_report(echo, template, target=target, threshold=threshold, detailed=json_output)
    if json_output:
        print(json.dumps(report, ensure_ascii=True, allow_nan=False))
        return 0
    score = report["current"]["score"]
    print(f"{report['label']} · {echo.cost} COST")
    if "left" in report:
        print(f"左侧 {report['left']['score']['current_score']:.2f} · 右减左 {report['difference']:+.2f}")
    elif echo.comparison_pending:
        print("左侧暂未识别，仅显示右侧评分")
    print(f"当前评分 {score['current_score']:.2f} · 理论最高 {score['potential_score']:.2f}")
    print(f"双暴概率 {score['double_crit_probability']:.2%}")
    print(f"理论最高分概率 {format_probability(score['potential_score_probability'])}")
    print(f"≥ {target:g} 分 {format_target_probability(score['target_probability'])} · 期望 {score['expected_score']:.2f}")
    print(score["advice"])
    for index, (row, points) in enumerate(zip(echo.main_rows + echo.sub_rows, score["row_scores"])):
        tier = "主词条" if index < len(echo.main_rows) else substat_tier_label(row.stat_name, row.value)
        print(f"{row.stat_name}  {row.value_text}  {tier}  +{points:.2f}")
    return 0


def main():
    parser = argparse.ArgumentParser(description="鸣潮声骸实时评分")
    parser.add_argument("--image", type=Path, metavar="PATH", help="评估本地游戏截图并输出到终端")
    parser.add_argument("--template", metavar="NAME", help="实时评分的备用模板，或截图评分的指定模板")
    parser.add_argument("--json", action="store_true", help="输出截图分析 JSON，包含排行、调谐预测和双栏分差")
    parser.add_argument("--target", type=float, help="截图目标分（默认 40）")
    parser.add_argument("--threshold", type=float, help="截图继续门槛百分比（默认自动）")
    args = parser.parse_args()
    if args.image is None and (args.json or args.target is not None or args.threshold is not None):
        parser.error("--json、--target 和 --threshold 需要配合 --image 使用")
    if args.template is not None and args.template not in template_names():
        parser.error(f"未知的评分模板：{args.template}")
    if args.image:
        try:
            target, threshold = parse_goals(40 if args.target is None else args.target,
                                            args.threshold)
        except ValueError:
            parser.error("目标分范围为 0–50，继续门槛范围为 0–100%。")
        try:
            return score_image(args.image, args.template, target=target, threshold=threshold, json_output=args.json)
        except OSError as error:
            parser.error(f"无法打开截图：{error}")
    if sys.platform != "win32":
        parser.error("实时评分需要 Windows")
    from wuwa_score.app import run

    run(args.template)
    return 0


if __name__ == "__main__":
    sys.exit(main())
