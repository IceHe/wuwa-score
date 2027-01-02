"""Run wuwa-score directly from its source directory."""

if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()

import argparse
from contextlib import redirect_stdout
from dataclasses import asdict, replace
import json
import os
from pathlib import Path
import sys

from wuwa_score.tuning import DEFAULT_STRATEGY
from wuwa_score.preferences import parse_target
from wuwa_score.scoring import (
    double_crit_target_probability, next_rolls, rank_templates,
    calculate_echo_score, default_template, format_double_crit_probability, format_probability, format_target_probability, format_template_label,
    find_template_name, substat_tier_label, template_for_echo_set,
)


def _panel_report(echo, score):
    return {
        "score": asdict(score),
        "main": [asdict(row) for row in echo.main_rows],
        "sub": [asdict(row) for row in echo.sub_rows],
    }


def image_report(echo, template=None, *, target=40, detailed=True):
    matched = echo.automatic_template if template is None else None
    temporary = template_for_echo_set(echo) if template is None and not (matched or echo.review) else None
    name = find_template_name(template) or template or matched or temporary or default_template()
    label = (f"自动匹配 · {temporary}" if temporary else
             format_template_label(name, automatic=matched is not None, user_specified=template is not None))

    def evaluate(item):
        return calculate_echo_score(name, item.cost, item.main_rows, item.sub_rows,
                                    target=target)

    score = evaluate(echo)
    report = dict(template=name, label=label, strategy=DEFAULT_STRATEGY,
                  current=_panel_report(echo, score),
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


def score_image(path, template, *, target=40, json_output=False):
    # Keep third-party startup messages out of machine-readable stdout.
    with redirect_stdout(sys.stderr):
        from PIL import Image
        from wuwa_score.ocr import EchoReader

        with Image.open(path) as image:
            reader = EchoReader()
            echo = reader.read(image)
            if (template is None and echo and not (echo.automatic_template or echo.review or echo.set_name)
                    and echo.anchors and echo.anchors[0].left > .5):
                from wuwa_score.details import read_details
                _, group = read_details(image.convert("RGB"), reader=reader)
                echo = replace(echo, set_name=group)
    if echo is None:
        print("未识别到完整的声骸面板。", file=sys.stderr)
        return 1
    report = image_report(echo, template, target=target, detailed=json_output)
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
    print(f"双暴概率 {format_double_crit_probability(echo.sub_rows)}")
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
    parser.add_argument("--template", metavar="NAME", help="为实时评分或截图评分指定模板")
    parser.add_argument("--json", action="store_true", help="输出截图分析 JSON，包含排行、调谐预测和双栏分差")
    parser.add_argument("--target", type=float, help="截图目标分（默认 40）")
    args = parser.parse_args()
    if args.image is None and (args.json or args.target is not None):
        parser.error("--json 和 --target 需要配合 --image 使用")
    if args.template is not None:
        template = find_template_name(args.template)
        if template is None:
            parser.error(f"未知的评分模板：{args.template}")
        args.template = template
    if args.image:
        try:
            target = parse_target(40 if args.target is None else args.target)
        except ValueError:
            parser.error("目标分范围为 0–50。")
        try:
            return score_image(args.image, args.template, target=target, json_output=args.json)
        except OSError as error:
            parser.error(f"无法打开截图：{error}")
    if sys.platform != "win32":
        parser.error("实时评分需要 Windows")
    from wuwa_score.app import run

    run(args.template)
    return 0


if __name__ == "__main__":
    from wuwa_score.paths import CACHE, FROZEN

    if FROZEN:
        # The OCR backend stores its compiled models relative to the working directory.
        CACHE.mkdir(parents=True, exist_ok=True)
        os.chdir(CACHE.parent)
    if FROZEN and sys.argv[1:] == ["--verify-install"]:
        from wuwa_score.app import ROOT, ScoreWindow
        from wuwa_score.build_info import package_version
        from wuwa_score.ocr import EchoReader
        from wuwa_score.damage import catalog
        from wuwa_score.damage_engine import DETAILS
        if set(catalog()["roles"]) != set(DETAILS):
            raise RuntimeError("Incomplete damage modules")
        from wuwa_score.resonator import portrait_fingerprints, _icons
        import onnxruntime
        import tkinter as tk
        import queue

        if not package_version(ROOT)[0] or not portrait_fingerprints() or not _icons():
            raise RuntimeError("Missing package metadata or assets")
        root = tk.Tk()
        root.withdraw()
        window = ScoreWindow(root, None, queue.SimpleQueue())
        reader = EchoReader()
        reader.model.text_detector
        window.close()
        sys.exit(0)
    sys.exit(main())
