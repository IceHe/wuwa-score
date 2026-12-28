"""Conservative reuse of unchanged label geometry for local number recognition."""
from collections import OrderedDict
from dataclasses import dataclass, replace
from hashlib import blake2b

import numpy as np
from PIL import ImageDraw

from .timing import timings
from .recognition import COST, RIGHT_HEADINGS, Echo, TextBox, clean, find_echo
from .review import MIN_CONFIDENCE, cell_image, raw_cells, row_candidate, valid_row


class CellCache:
    """Only reuse exact, high-confidence cell pixels on the same model."""
    def __init__(self, model):
        self.model = model
        self.results = OrderedDict()

    def text_recognizer(self, cells):
        keys = [(cell.shape, blake2b(cell.tobytes(), digest_size=16).digest()) for cell in cells]
        missing = {}
        for key, cell in zip(keys, cells):
            if key in self.results:
                self.results.move_to_end(key)
            else:
                missing[key] = cell
        if missing:
            started = timings.start()
            results = self.model.text_recognizer(list(missing.values()))
            timings.end("batch_recognizer", started)
            if len(results) != len(missing):
                return []
            fresh = dict(zip(missing, results))
            for key, result in fresh.items():
                if result[1] >= MIN_CONFIDENCE:
                    self.results[key] = result
            while len(self.results) > 128:
                self.results.popitem(last=False)
            return [fresh.get(key, self.results.get(key)) for key in keys]
        return [self.results[key] for key in keys]


def digest(image):
    return blake2b(image.tobytes(), digest_size=16).digest()


@dataclass(frozen=True)
class Layout:
    echo: Echo
    size: tuple
    signature: bytes
    numbers: tuple


def fingerprint(image, echo, origin, end):
    """Mask only known numeric cells. Include title, COST, labels and the next row."""
    width, height = image.size
    stop = min(1, max(echo.stat_end or 0, echo.anchors[-1].center_y + .066) + .025)
    panel = image.crop((origin, round(height * .08), end, round(height * stop)))
    draw = ImageDraw.Draw(panel)
    values = []
    for anchor in echo.anchors:
        cells = raw_cells(image, anchor)
        if not cells:
            return None
        value = cells[1]
        x = round(anchor.value_right * width - min(width, height * 16 / 9) * .060) - origin
        y = round((anchor.center_y - .015) * height) - round(height * .08)
        if x < 0 or x + value.width > panel.width or y < 0 or y + value.height > panel.height:
            return None
        draw.rectangle((x, y, x + value.width - 1, y + value.height - 1), fill=0)
        values.append(value)
    return digest(panel), values


def remember(image, echo, origin, end):
    if (not echo or echo.conflicts or not echo.anchors or not echo.confidences or min(echo.confidences) < MIN_CONFIDENCE
            or any(b.center_y - a.center_y < .030 for a, b in zip(echo.anchors, echo.anchors[1:]))):
        return None
    result = fingerprint(image, echo, origin, end)
    if result:
        signature, cells = result
        return Layout(echo, image.size, signature, tuple(map(digest, cells)))
    return None


def reuse(image, saved, origin, end, model):
    if not saved or image.size != saved.size:
        return None
    echo = saved.echo
    result = fingerprint(image, echo, origin, end)
    if not result or result[0] != saved.signature:
        return None
    cells = result[1]
    changed = [i for i, cell in enumerate(cells) if digest(cell) != saved.numbers[i]]
    if not changed:
        return echo
    results = model.text_recognizer([cell_image(cells[i]) for i in changed])
    if len(results) != len(changed):
        return None
    rows = list(echo.main_rows + echo.sub_rows)
    confidences = list(echo.confidences)
    for i, (text, confidence) in zip(changed, results):
        old = rows[i]
        row = row_candidate(old.stat_name.rstrip("%"), text)
        if (not valid_row(echo.cost, i, row) or row.stat_name != old.stat_name
                or not MIN_CONFIDENCE <= confidence <= 1):
            return None
        rows[i] = row
        confidences[i] = min(confidences[i], float(confidence))
    return replace(echo, main_rows=tuple(rows[:2]), sub_rows=tuple(rows[2:]), confidences=tuple(confidences))


def _ink_box(gray, x1, y1, x2, y2):
    """Find a single compact line of bright text inside a candidate cell."""
    cell = gray[y1:y2, x1:x2]
    if not cell.size:
        return None
    ink = cell >= 165
    ys, xs = np.nonzero(ink)
    if xs.size < 10 or ink.mean() > .5:
        return None
    return x1 + int(xs.min()), y1 + int(ys.min()), x1 + int(xs.max()) + 1, y1 + int(ys.max()) + 1


def read_grid(image, model, *, left=False):
    """Attempt the regular two-column stat grid. Reject uncertain boundaries wholesale."""
    w, h = image.size
    unit = min(w, h * 16 / 9)
    origin = w - round(unit * (.398 if left else .205))
    end = w - round(unit * (.234 if left else .035))
    if origin < 0 or end <= origin or h < 650:
        return None
    # Limit work on non-Echo screens. Numbers and names must both be present.
    gray = np.asarray(image.crop((origin, 0, end, round(.59 * h))).convert("L"))
    split = round(unit * .104)
    boxes = []
    for i in range(7):
        y = (.231 + i / 30) * h
        top, bottom = round(y - .016*h), round(y + .016*h)
        number = _ink_box(gray, split, top, gray.shape[1], bottom)
        name = _ink_box(gray, 0, top, split, bottom)
        if not number:
            break
        if (not name or abs(number[2] - gray.shape[1]) > .024 * unit
                or name[2] >= split - 1 or number[0] <= split + 1
                or any(not .011*h <= b[3]-b[1] <= .030*h or abs((b[1]+b[3])/2-y) > .005*h
                       for b in (name, number))):
            return None
        boxes.extend((name, number))
    if len(boxes) < 4:
        return None
    # The very next line must be the section heading, never an omitted last stat.
    after = round((.231 + (len(boxes)//2-1) / 30 + .017)*h)
    band = gray[after:after+round(.105*h)]
    lines = np.flatnonzero((band >= 165).sum(axis=1) >= 3)
    if not lines.size:
        return None
    first = after + int(lines[0])
    heading = _ink_box(gray, 0, first, gray.shape[1], first + round(.031*h))
    cost = _ink_box(gray, 0, round(.14*h), gray.shape[1], round(.212*h))
    if (not heading or not cost or heading[2] >= split or cost[3]-cost[1] > .044*h
            or heading[3]-heading[1] < .012*h):
        return None
    boxes.extend((heading, cost))
    margin = max(2, round(.003*h))
    batch = [cell_image(image.crop((origin+x-margin, y-margin, origin+r+margin, b+margin)))
             for x, y, r, b in boxes]
    results = model.text_recognizer(batch)
    if len(results) != len(boxes):
        return None
    texts = [TextBox(clean(text), (origin+x)/w, y/h, (origin+r)/w, (b-y)/h, float(conf))
             for (x, y, r, b), (text, conf) in zip(boxes, results)]
    cost_match = COST.fullmatch(texts[-1].text)
    if (not all(MIN_CONFIDENCE <= box.confidence <= 1 for box in texts)
            or texts[-2].text not in RIGHT_HEADINGS or not cost_match):
        return None
    echo = find_echo(texts, tuning=False)
    if echo is None or len(echo.anchors) != (len(boxes)-2)//2:
        return None
    if cost_match[1] != str(echo.cost):
        return None
    if not all(valid_row(echo.cost, i, row) for i, row in enumerate(echo.main_rows)):
        return None
    return echo
