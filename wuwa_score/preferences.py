"""Store the scoring window's template preferences in its install directory."""

import json
import logging
from pathlib import Path
from tempfile import TemporaryDirectory


def load_template_preferences(path):
    try:
        preferences = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, True
    except (OSError, ValueError) as error:
        logging.warning("Could not load scoring template preferences: %s", error)
        return None, True

    if not isinstance(preferences, dict):
        return None, True
    template = preferences.get("template")
    return template if isinstance(template, str) else None, preferences.get("auto_match") is not False


def save_template_preferences(path, template, auto_match):
    path.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps({"template": template, "auto_match": auto_match}, ensure_ascii=False)
    with TemporaryDirectory(dir=path.parent) as directory:
        temporary = Path(directory) / path.name
        temporary.write_text(content + "\n", encoding="utf-8")
        temporary.replace(path)
