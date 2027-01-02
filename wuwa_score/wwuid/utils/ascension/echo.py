import json
from pathlib import Path

echo_id_data = json.loads((Path(__file__).parents[1] / "echo.json").read_bytes())
