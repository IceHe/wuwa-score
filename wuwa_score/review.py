"""Bounded verification of uncertain stat rows. No game state or model ownership."""
from dataclasses import replace
from hashlib import blake2b
import re

import cv2
import numpy as np

from .recognition import INLINE_STAT, NUMBER, _stat_row, clean
from .scoring import MAX_MAINSTAT_VALUES, SUBSTAT_TIERS

CHECKING = "复核中"
UNCERTAIN = "待确认"
# Conservative starting thresholds, subject to calibration on labelled frames.
MIN_CONFIDENCE = .90
METHOD_WEIGHT = {"panel": 1., "detail": .95, "original": 1., "contrast": .90}


def valid_row(cost, index, row):
    if row is None:
        return False
    if index < 2:
        return row.value <= MAX_MAINSTAT_VALUES[cost][index].get(row.stat_name, 0)
    return row.value in SUBSTAT_TIERS.get(row.stat_name, ())


def raw_cells(image, anchor):
    """Return separate original-resolution name/number crops, or refuse ambiguous geometry."""
    if anchor.value_right is None or anchor.label_right is None:
        return None
    w, h = image.size
    layout = min(w, h * 16 / 9)
    y = anchor.center_y * h
    top, bottom = round(y - .015*h), round(y + .015*h)
    end = round(anchor.label_right*w + .003*layout)
    start = round(anchor.value_right*w - .060*layout)
    if end >= start or top < 0 or bottom > h or (anchor.value_left is not None and anchor.value_left*w < start):
        return None
    return (image.crop((round(anchor.left*w - .003*layout), top, end, bottom)),
            image.crop((start, top, round(anchor.value_right*w + .003*layout), bottom)))


def review_cells(image, anchor):
    cells = raw_cells(image, anchor)
    if cells:
        return cells
    if anchor.value_right is None:
        return ()
    w, h = image.size
    margin = .003 * min(w, h * 16 / 9)
    return (image.crop((round(anchor.left*w - margin), round((anchor.center_y - .015)*h),
                        round(anchor.value_right*w + margin), round((anchor.center_y + .015)*h))),)


def cell_image(cell, contrast=False):
    pixels = np.asarray(cell.convert("RGB"))
    gray = cv2.cvtColor(pixels, cv2.COLOR_RGB2GRAY)
    # Avoid stretching a short right-aligned number together with a wide blank margin.
    columns = np.flatnonzero(gray.max(axis=0) > max(135, np.median(gray) + 25))
    if columns.size:
        x, end = max(0, columns[0]-3), columns[-1]+4
        pixels, gray = pixels[:, x:end], gray[:, x:end]
    if contrast:
        scaled = cv2.resize(gray, None, fx=1.5, fy=1.5, interpolation=cv2.INTER_CUBIC)
        return cv2.cvtColor(cv2.normalize(scaled, None, 0, 255, cv2.NORM_MINMAX), cv2.COLOR_GRAY2BGR)
    return cv2.cvtColor(pixels, cv2.COLOR_RGB2BGR)


class Votes:
    """At most one vote per source pixel group, regardless of preprocessing."""
    def __init__(self):
        self.groups = {}

    def add(self, source, method, row, confidence):
        if row is None or not .60 <= confidence <= 1:
            return
        group = self.groups.setdefault(source, {})
        if method not in group:
            group[method] = (row, float(confidence) * METHOD_WEIGHT[method])

    def winner(self):
        totals, samples, rows = {}, {}, {}
        for group in self.groups.values():
            weights = {}
            for row, weight in group.values():
                key = row.stat_name, row.value
                rows[key] = row
                samples[key] = samples.get(key, 0) + 1
                weights[key] = max(weight, weights.get(key, 0))
            scale = max(1., sum(weights.values()))
            for key, weight in weights.items():
                totals[key] = totals.get(key, 0.) + weight / scale
        if not totals:
            return None
        order = sorted(totals, key=totals.get, reverse=True)
        best = order[0]
        runner = totals[order[1]] if len(order) > 1 else 0.
        if samples[best] >= 2 and totals[best] >= .82 and totals[best] - runner >= .35:
            return rows[best]
        return None


def row_candidate(label, number):
    number = clean(number)
    return _stat_row(clean(label), number) if re.fullmatch(NUMBER, number) else None


def pixel_key(cells):
    return blake2b(b"".join(cell.tobytes() for cell in cells), digest_size=16).digest()


def needs_review(panel, index):
    return (panel.confidences[index] < MIN_CONFIDENCE or
            any(i == index for i, _, _ in panel.conflicts))


def provisional(echo):
    if echo is None:
        return None
    left = provisional(echo.comparison_left)
    uncertain = echo.conflicts or any(c < MIN_CONFIDENCE for c in echo.confidences)
    if uncertain or left is not echo.comparison_left:
        return replace(echo, review=CHECKING if uncertain else echo.review, comparison_left=left)
    return echo


def review_status(echo):
    if echo is None:
        return ""
    left = echo.comparison_left.review if echo.comparison_left else ""
    return CHECKING if CHECKING in (echo.review, left) else echo.review or left


class Review:
    """One pending selection. Run one batched pass per call on the scanner thread."""
    def __init__(self, echo, image, *, tight=False):
        self.echo = echo
        self.tight = tight
        self.ballots = {}
        self.original_cells = {}
        self.attempt = 0
        for side, panel in enumerate((echo, echo.comparison_left)):
            if panel is None or not panel.review:
                continue
            for i, (anchor, row, conf) in enumerate(zip(panel.anchors, panel.main_rows + panel.sub_rows,
                                                      panel.confidences)):
                if needs_review(panel, i) and (cells := review_cells(image, anchor)):
                    self.original_cells[side, i] = cells
                    votes = self.ballots[side, i] = Votes()
                    source = pixel_key(cells)
                    votes.add(source, "panel", row, conf)
                    for index, other, score in panel.conflicts:
                        if index == i:
                            votes.add(source, "detail", other, score)

    def step(self, image, model):
        """Pass None to review the original crops while a material preview obscures them."""
        method = ("original", "contrast")[self.attempt]
        self.attempt += 1
        work, batch = [], []
        for side, panel in enumerate((self.echo, self.echo.comparison_left)):
            if not panel or panel.review != CHECKING:
                continue
            for index, anchor in enumerate(panel.anchors):
                if not needs_review(panel, index):
                    continue
                cells = self.original_cells.get((side, index)) if image is None else review_cells(image, anchor)
                if not cells:
                    continue
                source = pixel_key(cells)
                votes = self.ballots[side, index]
                work.append((votes, source, panel.cost, index, len(batch), len(cells)))
                if self.tight and len(cells) == 2:
                    label, number = cells
                    row = (panel.main_rows + panel.sub_rows)[index]
                    # In enhancement panels the icon can join a short label's OCR box.
                    # Keep two characters plus padding, scaled with the row height.
                    left = 0
                    if anchor.left < .5 and row.stat_name.rstrip("%") in ("攻击", "防御", "生命"):
                        left = max(0, label.width - round(2.2 * label.height))
                    margin = round(label.height * .15) if index >= 2 else 0
                    cells = (label.crop((left, margin, label.width, label.height - margin)), number)
                batch.extend(cell_image(cell, method == "contrast") for cell in cells)
        if batch:
            results = model.text_recognizer(batch)
            if len(results) == len(batch):
                for votes, source, cost, index, start, count in work:
                    text, confidence = results[start]
                    if count == 1:
                        inline = INLINE_STAT.fullmatch(clean(text))
                        candidate = row_candidate(*inline.groups()) if inline else None
                    else:
                        number, other = results[start + 1]
                        confidence = min(confidence, other)
                        candidate = row_candidate(text, number)
                    if valid_row(cost, index, candidate):
                        votes.add(source, method, candidate, confidence)
        left = self._resolve(1, self.echo.comparison_left)
        self.echo = replace(self._resolve(0, self.echo), comparison_left=left)
        return self.echo

    def _resolve(self, side, panel):
        if panel is None or panel.review != CHECKING:
            return panel
        rows = list(panel.main_rows + panel.sub_rows)
        for i in range(len(panel.confidences)):
            if not needs_review(panel, i):
                continue
            votes = self.ballots.get((side, i))
            winner = votes.winner() if votes else None
            if winner is None:
                return replace(panel, review=UNCERTAIN if self.attempt >= 2 else CHECKING)
            rows[i] = winner
        if len({r.stat_name for r in rows[2:]}) != len(rows[2:]):
            return replace(panel, review=UNCERTAIN if self.attempt >= 2 else CHECKING)
        return replace(panel, main_rows=tuple(rows[:2]), sub_rows=tuple(rows[2:]), review="", conflicts=())
