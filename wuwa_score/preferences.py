"""Store the scoring window's template preferences in its install directory."""

import json
import logging
from pathlib import Path
from tempfile import TemporaryDirectory


MODES = ("标准", "详细")
DEFAULT_LIMITS = (45, 42, 40, 35, 30)


def parse_limits(values):
    if not isinstance(values, (tuple, list)) or len(values) != 5:
        raise ValueError("expected five grade thresholds")
    limits = tuple(round(float(value), 2) for value in values)
    if not (50 >= limits[0] > limits[1] > limits[2] > limits[3] > limits[4] > 0):
        raise ValueError("invalid grade thresholds")
    return limits


def parse_goals(target, threshold):
    target = float(target)
    if threshold is None or str(threshold).strip().lower() in ("自动", "auto", ""):
        if not 0 <= target <= 50:
            raise ValueError("invalid target")
        return round(target, 2), None
    threshold = float(threshold)
    if not (0 <= target <= 50 and 0 <= threshold <= 100):
        raise ValueError("invalid goal")
    return round(target, 2), round(threshold, 2)


def load_template_preferences(path, switches=None):
    try:
        preferences = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, True, 40, None, "详细", DEFAULT_LIMITS
    except (OSError, ValueError) as error:
        logging.warning("Could not load scoring template preferences: %s", error)
        return None, True, 40, None, "详细", DEFAULT_LIMITS

    if not isinstance(preferences, dict):
        return None, True, 40, None, "详细", DEFAULT_LIMITS
    if switches is not None:
        for key in switches:
            if isinstance(preferences.get(key), bool):
                switches[key] = preferences[key]
    template = preferences.get("template")
    try:
        threshold = preferences.get("threshold")
        # Old versions persisted the default even when only changing unrelated settings.
        if "threshold_mode" not in preferences and threshold == 20:
            threshold = None
        goals = parse_goals(preferences.get("target", 40), threshold)
    except (TypeError, ValueError, OverflowError):
        goals = (40, None)
    mode = preferences.get("overlay_mode")
    if mode == "极简":
        mode = "标准"
    try:
        limits = parse_limits(preferences.get("grade_limits", DEFAULT_LIMITS))
    except (ValueError, TypeError, OverflowError):
        limits = DEFAULT_LIMITS
    return (template if isinstance(template, str) else None, preferences.get("auto_match") is not False,
            *goals, mode if mode in MODES else "详细", limits)


def save_template_preferences(path, template, auto_match, target, threshold, mode, limits, *, topmost=False, overlay_enabled=True, prefer_gpu=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(dict(template=template, auto_match=auto_match, target=target,
                              threshold=threshold, threshold_mode="auto" if threshold is None else "fixed",
                              overlay_mode=mode, grade_limits=limits, topmost=topmost,
                              overlay_enabled=overlay_enabled, prefer_gpu=prefer_gpu), ensure_ascii=False)
    with TemporaryDirectory(dir=path.parent) as directory:
        temporary = Path(directory) / path.name
        temporary.write_text(content + "\n", encoding="utf-8")
        temporary.replace(path)
