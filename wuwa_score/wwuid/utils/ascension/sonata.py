# Adapted for wuwa-score from WutheringWavesUID (GPL-3.0-or-later). See NOTICE.md.
from pathlib import Path

import logging
logger = logging.getLogger(__name__)
import json
from pydantic import BaseModel, Field

sonata_id_data = json.loads((Path(__file__).parents[1] / "sonata.json").read_bytes())


class SonataSet(BaseModel):
    desc: str = Field(default="")
    effect: str = Field(default="")
    param: list[str] = Field(default_factory=list)


class WavesSonataResult(BaseModel):
    name: str = Field(default="")
    set: dict[str, SonataSet] = Field(default_factory=dict)

    def piece(self, piece_count: str | int) -> SonataSet | None:
        """获取件套效果"""
        return self.set.get(str(piece_count), None)

    def full_piece_effect(self) -> int:
        """获取套装最大件数"""
        return max(int(key) for key in self.set.keys())


def get_sonata_detail(sonata_name: str | None) -> WavesSonataResult:
    result = WavesSonataResult()
    if sonata_name is None or str(sonata_name) not in sonata_id_data:
        logger.exception(f"get_sonata_detail sonata_name: {sonata_name} not found")
        return result

    return WavesSonataResult(**sonata_id_data[sonata_name])
