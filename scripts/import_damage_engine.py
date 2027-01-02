"""Import the reviewed subset of MoonShadow1976/WutheringWavesUID from a local checkout."""
import json
from pathlib import Path
import subprocess
import sys

REVISION = "982e42a36205a20d32f7d2e4e1ae78e55defa08e"
DEST = Path(__file__).resolve().parents[1] / "wuwa_score" / "wwuid"


def write(name, content):
    path = DEST / name
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = (line.rstrip() for line in content.rstrip().splitlines())
    path.write_text("\n".join(lines) + ("\n" if content else ""), encoding="utf-8", newline="\n")


def convert(name, text):
    if name == "api/model.py":
        text = ("from typing import Literal\nfrom pydantic import BaseModel\n\n\n" +
                text[text.index("class Role("):text.index("class RoleList(")] +
                text[text.index("class Chain("):text.index("class CalabashData(")])
    if name in ("ascension/char.py", "ascension/weapon.py", "ascension/sonata.py"):
        kind = Path(name).stem
        start = {"char": "class WavesCharResult", "weapon": "class WavesWeaponResult",
                 "sonata": "class SonataSet"}[kind]
        imports = text.split("MAP_PATH =")[0].split("from .model import")[0]
        imports = imports.replace("from msgspec import json as msgjson", "import json")
        text = (imports.rstrip() + f'\n\n{kind}_id_data = json.loads((Path(__file__).parents[1] / "{kind}.json").read_bytes())'
                + "\n\n\n" + text[text.index(start):].split(f"def get_{kind}_model(")[0])
    if name == "damage/damage.py":
        text = text.replace("result = eval(express)", "from ...arithmetic import evaluate\n        result = evaluate(express)")
    text = text.replace("from gsuid_core.logger import logger", "import logging\nlogger = logging.getLogger(__name__)")
    return "# Adapted for wuwa-score from WutheringWavesUID (GPL-3.0-or-later). See NOTICE.md.\n" + text


def main(repo):
    if subprocess.check_output(["git", "-C", repo, "rev-parse", "HEAD"], text=True).strip() != REVISION:
        raise ValueError("Unexpected revision")
    src = repo / "WutheringWavesUID" / "utils"
    write("LICENSE.txt", (repo / "LICENSE").read_text(encoding="utf-8"))
    for folder in ("", "api", "ascension", "calc", "damage", "map", "map/damage", "resource"):
        write(Path("utils") / folder / "__init__.py", "")
    for pattern in ("api/model*.py", "ascension/constant.py", "ascension/char.py", "ascension/weapon.py",
                    "ascension/sonata.py", "calc/__init__.py", "damage/*.py", "map/damage/damage*.py",
                    "resource/constant.py"):
        for path in sorted(src.glob(pattern)):
            if path.name in ("team.py", "probe.py"):
                continue
            name = path.relative_to(src).as_posix()
            write("utils/" + name, convert(name, path.read_text(encoding="utf-8")))
    ids = sorted(p.stem.split("_")[1] for p in (src / "map/damage").glob("damage_*.py"))
    registry = (src / "map/damage/register.py").read_text(encoding="utf-8")
    aliases = registry[registry.index("SPECIAL_ID_TO_MODULE"):].split("\n}")[0] + "\n}"
    imports = ["from . import damage_" + i for i in ids]
    entries = [f'    "{i}": damage_{i}.damage_detail,' for i in ids]
    write("utils/map/damage/register.py", "\n".join(imports + [aliases, "DETAILS = {"] + entries +
          ["}", "for alias, original in SPECIAL_ID_TO_MODULE.items():", "    DETAILS[alias] = DETAILS[original]"]))
    catalog = {}
    for kind in ("char", "weapon", "sonata", "echo"):
        values = {}
        for p in sorted((src / "map/detail_json" / kind).glob("*.json")):
            data = json.loads(p.read_bytes())
            if kind in ("char", "weapon"):
                data["stats"] = {"6": {"90": data["stats"]["6"]["90"]}}
                for key in ("ascensions", "statsWeakness", "tags", "chains", "desc"):
                    data.pop(key, None)
            values[p.stem] = data
        if kind == "echo":
            write("utils/ascension/echo.py", 'import json\nfrom pathlib import Path\n\necho_id_data = json.loads((Path(__file__).parents[1] / "echo.json").read_bytes())')
            write("utils/echo.json", json.dumps({k: {"skill": {"params": v["skill"]["params"]}} for k,v in values.items()}, ensure_ascii=False))
        else:
            write(f"utils/{kind}.json", json.dumps(values, ensure_ascii=False, separators=(",", ":")))
        if kind == "char":
            catalog["roles"] = {k: [v["name"], v["weaponTypeId"]] for k, v in values.items()}
        elif kind == "weapon":
            catalog["weapons"] = {k: [v["name"], v["type"], v["starLevel"]] for k, v in values.items()}
        elif kind == "echo":
            catalog["echoes"] = {k: [v["name"], (1, 3, 4, 4)[v["intensityCode"]], list(v["group"])] for k, v in values.items()}
            catalog["sets"] = {group["name"]: int(i) for e in values.values() for i, group in e["group"].items()}
    names = json.loads((src / "alias/weapon_alias.json").read_bytes())
    catalog["signature"] = {a[:-2]: name for name, aliases in names.items() for a in aliases if a.endswith("专武")}
    write("catalog.json", json.dumps(catalog, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
