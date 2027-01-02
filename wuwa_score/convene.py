"""Read the Convene currency bar and save balances by player ID."""

from dataclasses import dataclass, replace
import json
import logging
import time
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
BALANCE_KEYS = ("lunite", "astrite", "character", "weapon", "standard")
RECHECK_SECONDS = 5
MAX_AGE = 24 * 3600


@dataclass(frozen=True)
class Pulls:
    lunite: int | None = None
    astrite: int | None = None
    character: int | None = None
    weapon: int | None = None
    standard: int | None = None
    cached: frozenset[str] = frozenset()

    @property
    def limited_total(self):
        resources = (self.lunite, self.astrite, self.character, self.weapon)
        if all(value is None for value in resources):
            return None
        return (((self.lunite or 0) + (self.astrite or 0)) // PULL_COST
                + (self.character or 0) + (self.weapon or 0))

    @property
    def limited_complete(self):
        return None not in (self.lunite, self.astrite, self.character, self.weapon)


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


class PlayerIdReader:
    """Read the bottom-right UID independently of the selected Echo."""
    def __init__(self):
        self.signature = None
        self.account = None

    def read(self, image, model):
        width, height = image.size
        scale = min(width / 1600, height / 900)
        cell = image.crop((width-round(137*scale), height-round(20*scale),
                           width-round(42*scale), height)).resize((95, 20))
        rgb = np.asarray(cell)[:, :, :3]
        signature = rgb.tobytes()
        if self.signature == signature:
            return self.account
        self.signature = None
        self.account = None
        if rgb.min(axis=2).max() < 150:
            return None
        # Require agreement at two scales before opening a player's archive.
        results = model.text_recognizer([rgb, cv2.resize(rgb, (190, 40))])
        if len(results) == 2:
            (first, a), (second, b) = results
            if first == second and _player_id(first) and min(a, b) >= .95:
                self.signature = signature
                self.account = first
        return self.account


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
        times = record.get("updated", {})
        if not isinstance(times, dict):
            return Pulls()
        now = time.time()
        values = {}
        for key in BALANCE_KEYS:
            value, stamp = record.get(key), times.get(key)
            if (type(value) is int and 0 <= value < 10**8 and type(stamp) is int
                    and 0 <= now - stamp < MAX_AGE):
                values[key] = value
                self.updated[key] = stamp
        return Pulls(**values, cached=frozenset(values))

    def _save(self):
        if self.saved is None:
            return
        record = {key: getattr(self.balances, key) for key in BALANCE_KEYS}
        record["updated"] = self.updated.copy()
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
        self.misses = self.unknown = 0
        self.updated = {}
        self.pending = None
        self.stable = None
        self.recheck = 0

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
        # Only reuse a complete, twice-read bar. Never confirm from cached OCR.
        signature = tuple((key, cell.shape, cell.tobytes()) for key, cell in cells.items())
        if (self.stable is not None and self.stable[0] is model
                and self.stable[1] == signature and time.monotonic() < self.recheck):
            return self.balances
        self.stable = None
        results = model.text_recognizer(list(cells.values()))
        texts = {key: text.strip() for key, (text, confidence) in zip(cells, results)
                 if confidence >= (0.85 if key in ("title", "pool") else 0.95)}
        field = TICKET_FIELDS.get(texts.get("pool"))
        if field is None and texts.get("title") != "唤取":
            return self._miss()

        account = texts.get("account", "")
        self.misses = 0
        if not _player_id(account):
            self.pending = None
            self.unknown += 1
            if self.unknown >= 2:
                self.reset()
            return self.balances or Pulls()

        if self.account is not None and account != self.account:
            # A missing ID or banner fade on the next frame must not revive old balances.
            self.reset()
            self.balances = Pulls()
        self.unknown = 0
        values = {}
        for name in ("lunite", "astrite", "ticket"):
            value = texts.get(name, "")
            key = field if name == "ticket" else name
            if key and value.isdecimal() and len(value) <= 8:
                values[key] = int(value)

        previous = self.pending
        self.pending = account, values
        if previous is None or previous[0] != account:
            return self.balances if account == self.account else Pulls()
        if self.account != account:
            self.account = account
            self.updated = {}
            self.balances = self._restore(account)

        confirmed = {k: v for k, v in values.items() if previous[1].get(k) == v}
        now = int(time.time())
        changes = {}
        cached = set(self.balances.cached)
        for key, stamp in list(self.updated.items()):
            if key not in confirmed and now - stamp >= 60:
                cached.add(key)
            if now - stamp >= MAX_AGE:
                changes[key] = None
                cached.discard(key)
                del self.updated[key]
        for key, value in confirmed.items():
            # Refresh timestamps on revisits, without writing on every scan.
            if (getattr(self.balances, key) != value or key in cached
                    or now - self.updated.get(key, 0) >= 60):
                self.updated[key] = now
                changes[key] = value
            cached.discard(key)
        self.balances = replace(self.balances, **changes, cached=frozenset(cached))
        if changes:
            self._save()
        if len(confirmed) == 3:
            self.stable = model, signature
            self.recheck = time.monotonic() + RECHECK_SECONDS
        return self.balances

    def _miss(self):
        # Allow a short fade between banners.
        self.stable = self.pending = None
        self.misses += 1
        if self.misses >= 2:
            self.reset()
        return self.balances
