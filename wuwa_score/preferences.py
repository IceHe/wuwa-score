"""Store the scoring window's template preferences in its install directory."""

import json
import logging
from pathlib import Path
from tempfile import TemporaryDirectory

from .tuning import DEFAULT_DEPTH, DEPTHS, DEFAULT_STRATEGY, DEFAULT_WEIGHTS, PRESETS, validate_weights


AUTO_TEMPLATE = "自动匹配"
DEFAULT_LIMITS = (45, 42, 40, 35, 30)


def parse_limits(values):
    if not isinstance(values, (tuple, list)) or len(values) != 5:
        raise ValueError("expected five grade thresholds")
    limits = tuple(round(float(value), 2) for value in values)
    if not (50 >= limits[0] > limits[1] > limits[2] > limits[3] > limits[4] > 0):
        raise ValueError("invalid grade thresholds")
    return limits


def parse_target(target):
    target = float(target)
    if not 0 <= target <= 50:
        raise ValueError("invalid target")
    return round(target, 2)


def load_template_preferences(path, switches=None):
    try:
        preferences = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, True, 40, DEFAULT_LIMITS
    except (OSError, ValueError) as error:
        logging.warning("Could not load scoring template preferences: %s", error)
        return None, True, 40, DEFAULT_LIMITS

    if not isinstance(preferences, dict):
        return None, True, 40, DEFAULT_LIMITS
    if switches is not None:
        for key in switches:
            if isinstance(preferences.get(key), bool):
                switches[key] = preferences[key]
        shortcut = preferences.get("rescan_key")
        if isinstance(shortcut, str):
            switches["rescan_key"] = shortcut
        depth = preferences.get("depth")
        switches["depth"] = depth if isinstance(depth, str) and depth in DEPTHS else DEFAULT_DEPTH
        strategy = preferences.get("strategy")
        switches["strategy"] = strategy if strategy in (*PRESETS, "自定义") else DEFAULT_STRATEGY
        try:
            switches["custom_weights"] = validate_weights(preferences.get("custom_weights"))
        except (TypeError, ValueError, OverflowError):
            switches["custom_weights"] = DEFAULT_WEIGHTS
    position = preferences.get("window_position")
    if switches is not None and isinstance(position, list) and len(position) == 2 and all(
            type(coord) is int and -2**31 <= coord < 2**31 for coord in position):
        switches["window_position"] = tuple(position)
    template = preferences.get("template")
    try:
        target = parse_target(preferences.get("target", 40))
    except (TypeError, ValueError, OverflowError):
        target = 40
    try:
        limits = parse_limits(preferences.get("grade_limits", DEFAULT_LIMITS))
    except (ValueError, TypeError, OverflowError):
        limits = DEFAULT_LIMITS
    return (template if isinstance(template, str) else None, preferences.get("auto_match") is not False,
            target, limits)


def save_template_preferences(path, template, auto_match, target, limits, *,
                              topmost=True, overlay_enabled=True,
                              prefer_gpu=True, window_position=None, rescan_key="",
                              strategy=DEFAULT_STRATEGY, custom_weights=DEFAULT_WEIGHTS, depth=DEFAULT_DEPTH):
    path.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(dict(template=template, auto_match=auto_match, target=target,
                              grade_limits=limits, topmost=topmost, window_position=window_position,
                              overlay_enabled=overlay_enabled, rescan_key=rescan_key,
                              prefer_gpu=prefer_gpu, strategy=strategy, depth=depth, custom_weights=custom_weights), ensure_ascii=False)
    with TemporaryDirectory(dir=path.parent) as directory:
        temporary = Path(directory) / path.name
        temporary.write_text(content + "\n", encoding="utf-8")
        temporary.replace(path)
