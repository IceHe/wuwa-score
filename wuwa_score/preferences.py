"""Store the scoring window's template preferences in its install directory."""

import json
import logging
from pathlib import Path
from tempfile import TemporaryDirectory


def parse_goals(target, threshold):
    target, threshold = float(target), float(threshold)
    if not (0 <= target <= 50 and 0 <= threshold <= 100):
        raise ValueError("invalid goal")
    return round(target, 2), round(threshold, 2)


def load_template_preferences(path):
    try:
        preferences = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, True, 40, 20
    except (OSError, ValueError) as error:
        logging.warning("Could not load scoring template preferences: %s", error)
        return None, True, 40, 20

    if not isinstance(preferences, dict):
        return None, True, 40, 20
    template = preferences.get("template")
    try:
        goals = parse_goals(preferences.get("target", 40), preferences.get("threshold", 20))
    except (TypeError, ValueError, OverflowError):
        goals = (40, 20)
    return template if isinstance(template, str) else None, preferences.get("auto_match") is not False, *goals


def save_template_preferences(path, template, auto_match, target, threshold):
    path.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(dict(template=template, auto_match=auto_match, target=target,
                              threshold=threshold), ensure_ascii=False)
    with TemporaryDirectory(dir=path.parent) as directory:
        temporary = Path(directory) / path.name
        temporary.write_text(content + "\n", encoding="utf-8")
        temporary.replace(path)
