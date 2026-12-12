"""Read the Convene currency bar and save balances by player ID."""

from dataclasses import asdict, dataclass, fields, replace
import json
import logging
from pathlib import Path
from tempfile import TemporaryDirectory

import cv2
import numpy as np


TICKET_FIELDS = {
    "角色活动唤取": "character",
    "武器活动唤取": "weapon",
    "角色常驻唤取": "standard",
    "武器常驻唤取": "standard",
}
PULL_COST = 160


@dataclass(frozen=True)
class Pulls:
    lunite: int | None = None
    astrite: int | None = None
    character: int | None = None
    weapon: int | None = None
    standard: int | None = None

    def lines(self):
        def ticket(value):
            return "—" if value is None else f"{value} 抽"

        def currency(value):
            if value is None:
                return "—"
            pulls, remainder = divmod(value, PULL_COST)
            return f"{value}  →  {pulls} 抽  余 {remainder}"

        resources = (self.lunite, self.astrite, self.character, self.weapon)
        total = ((self.lunite or 0) + (self.astrite or 0)) // PULL_COST
        total += (self.character or 0) + (self.weapon or 0)
        label = "已知限定" if None in resources else "限定合计"
        return (
            f"{label} {ticket(total if any(v is not None for v in resources) else None)}",
            f"月相  {currency(self.lunite)}",
            f"星声  {currency(self.astrite)}",
            f"限定角色券 {ticket(self.character)}    限定武器券 {ticket(self.weapon)}",
            f"常驻共用  {ticket(self.standard)}",
        )


def _digits(cell):
    # The numbers are right-aligned and can be as short as a single zero.
    gray = cell.min(axis=2)
    columns = np.flatnonzero(gray.max(axis=0) > 165)
    if not columns.size:
        return None
    crop = 255 - gray[:, columns[0]:columns[-1] + 1]
    padded = np.pad(crop, ((0, 0), (3, 3)), constant_values=255)
    return cv2.cvtColor(padded, cv2.COLOR_GRAY2BGR)


def _player_id(value):
    return value.isascii() and value.isdecimal() and len(value) == 9


def _load_balances(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("expected an object keyed by player ID")
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        logging.warning("Could not load saved Convene balances: %s", error)
        return None
    return data


class ConveneReader:
    def __init__(self, path=None):
        self.path = path
        self.saved = _load_balances(path) if path is not None else None
        self.reset()

    def _restore(self, account):
        record = (self.saved or {}).get(account)
        if not isinstance(record, dict):
            return Pulls()
        values = {field.name: record.get(field.name) for field in fields(Pulls)}
        return Pulls(**{key: value for key, value in values.items()
                        if type(value) is int and value >= 0})

    def _save(self):
        if self.saved is None:
            return
        record = asdict(self.balances)
        if self.saved.get(self.account) == record:
            return
        data = {**self.saved, self.account: record}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(dir=self.path.parent) as directory:
                temporary = Path(directory) / self.path.name
                temporary.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
                temporary.replace(self.path)
        except OSError as error:
            logging.warning("Could not save Convene balances: %s", error)
        else:
            self.saved = data

    def reset(self):
        self.account = None
        self.balances = None
        self.misses = 0

    def read(self, image, model):
        # The currency bar is right anchored. Check the three plus buttons
        # before running any OCR on unrelated game screens.
        width, height = image.size
        scale = min(width / 1600, height / 900)

        def crop(left, top, right, bottom, *, align_right=False):
            origin = width - 1600 * scale if align_right else 0
            region = image.crop((round(origin + left * scale), round(top * scale),
                                 round(origin + right * scale), round(bottom * scale)))
            return np.asarray(region.resize((right - left, bottom - top)))[:, :, :3]

        for x in (755, 1046, 1337):
            button = crop(x - 12, 42, x + 12, 66, align_right=True)
            if not 30 <= np.count_nonzero(button.min(axis=2) > 190) <= 180:
                return self._miss()

        cells = {
            "title": crop(87, 41, 139, 74),
            "pool": crop(351, 140, 515, 175),
            "account": crop(1463, 880, 1558, 900, align_right=True),
        }
        for name, end in (("lunite", 715), ("astrite", 1006), ("ticket", 1297)):
            digits = _digits(crop(end - 142, 39, end, 70, align_right=True))
            if digits is not None:
                cells[name] = digits
        results = model.text_recognizer(list(cells.values()))
        texts = {key: text.strip() for key, (text, confidence) in zip(cells, results)
                 if confidence >= (0.85 if key in ("title", "pool") else 0.95)}
        field = TICKET_FIELDS.get(texts.get("pool"))
        if field is None and texts.get("title") != "唤取":
            return self._miss()

        account = texts.get("account", "")
        self.misses = 0
        identified = _player_id(account)
        if identified and self.account != account:
            self.account = account
            self.balances = self._restore(account)
        elif not identified and self.account is not None:
            # Keep the last display through a missed ID without attributing
            # this frame's values to the previously recognized player.
            return self.balances
        changes = {}
        for name in ("lunite", "astrite", "ticket"):
            value = texts.get(name, "")
            target = field if name == "ticket" else name
            if target and value.isdecimal() and len(value) <= 8:
                changes[target] = int(value)
        self.balances = replace(self.balances or Pulls(), **changes)
        if identified and changes:
            self._save()
        return self.balances

    def _miss(self):
        # Allow a short fade between banners.
        self.misses += 1
        if self.misses >= 2:
            self.reset()
        return self.balances
