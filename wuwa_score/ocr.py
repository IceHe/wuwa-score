"""Standalone adapter for the PP-OCRv6 small models used by installed OKWW."""

from dataclasses import dataclass, replace
import logging
import os
import re

import cv2
import numpy as np
from PIL import Image, ImageDraw

from . import layout
from .predictors import DetailOcr
from .timing import timings
from .recognition import TextBox, clean, find_echo, find_equipped_names, missing_stat_lines, stat_region
from .resonator import ResonatorTracker, selected_portrait
from .template_aliases import ROLE_NOTES


OCR_OPTIONS = {"use_npu": False, "use_angle_cls": False, "det_limit_side_len": 1280}


def load_gpu_model():
    try:
        from .directml import DirectMLOcr
        return DirectMLOcr(use_openvino=False, **OCR_OPTIONS)
    except Exception as error:
        logging.getLogger(__name__).info("DirectML OCR unavailable: %s", error)
        return None


@dataclass(frozen=True, eq=False)
class TuningSignature:
    name: np.ndarray
    level: np.ndarray
    labels: np.ndarray
    preview: bool


@dataclass(frozen=True, eq=False)
class PanelSignature:
    stats: tuple
    title: tuple | None
    card: tuple[float, float] | None
    left_count: int = 0
    tuning: TuningSignature | None = None
    slot: int | None = None


def _stat_columns(width, height, echo):
    layout_width = min(width, height * 16 / 9)
    label_left = min(anchor.left for anchor in echo.anchors) * width
    fallback_right = layout_width * 0.37 if label_left < width / 2 else width - layout_width * 0.025
    value_right = max((anchor.value_right * width for anchor in echo.anchors
                       if anchor.value_right is not None), default=fallback_right)
    label_right = max((anchor.label_right * width for anchor in echo.anchors
                       if anchor.label_right is not None), default=label_left + layout_width * 0.10)
    return (label_left, label_right + layout_width * 0.010,
            value_right - layout_width * 0.052, min(width, value_right + layout_width * 0.012))


def _text_signature(image, region, *, white_text=False):
    crop = image.crop(tuple(round(coordinate) for coordinate in region))
    scale = 900 / image.height
    size = (max(1, round(crop.width * scale)), max(1, round(crop.height * scale)))
    if white_text and crop.mode == "RGB":
        # The model can shine through the translucent stat rows. White
        # glyphs are bright in every channel, unlike the moving color below.
        red, green, blue = cv2.split(np.asarray(crop))
        gray = Image.fromarray(cv2.min(cv2.min(red, green), blue))
    else:
        gray = crop.convert("L")
    pixels = np.asarray(gray.resize(size, Image.Resampling.BILINEAR))
    contrast = pixels - cv2.erode(pixels, None)
    return pixels, (pixels >= 155) & (contrast >= 30)


# Sample the upper-left arc, away from COST, level and set badges.
_angles = np.linspace(-1.4, .55, 41)[:, None]
_radii = np.array([46, 35, 35, 35, 35])[:, None, None] + np.arange(-2, 3)
_arc_x = np.rint(92 - _radii * np.cos(_angles)).astype(int) - 30
_arc_y = np.rint(np.array([206, 345, 435, 525, 615])[:, None, None]
                 + _radii * np.sin(_angles)).astype(int) - 145


def slot_bounds(width, height):
    scale = min(width / 1600, height / 900)
    return tuple(round(x * scale) for x in (30, 145, 100, 650))


def equipped_slot(strip):
    pixels = np.asarray(strip.resize((70, 505), Image.Resampling.BILINEAR).convert("RGB"))
    red, green, blue = pixels[_arc_y, _arc_x, :3].astype(np.int16).transpose(3, 0, 1, 2)
    gold = (red > 165) & (green > 150) & (red - blue > 18)
    matches = np.flatnonzero(gold.any(axis=2).sum(axis=1) >= 27)
    return int(matches[0]) if len(matches) == 1 else None


def _selected_card(image):
    # The equipped/inventory list is at the left edge. Look for perpendicular
    # gold strokes around a card, rather than the model in the middle.
    width, height = image.size
    panel = image.crop((0, round(height * 0.11),
                        round(min(width, height * 16 / 9) * 0.46), round(height * 0.89)))
    size = (round(panel.width * 450 / height), round(panel.height * 450 / height))
    scaled = panel.resize(size, Image.Resampling.BILINEAR)
    if scaled.mode != "RGB":
        scaled = scaled.convert("RGB")
    hsv = cv2.cvtColor(np.asarray(scaled), cv2.COLOR_RGB2HSV)
    gold = cv2.inRange(hsv, (13, 26, 177), (41, 220, 255))
    horizontal = cv2.morphologyEx(gold, cv2.MORPH_OPEN, np.ones((1, 21), np.uint8))
    vertical = cv2.morphologyEx(gold, cv2.MORPH_OPEN, np.ones((19, 1), np.uint8))
    border = cv2.dilate(horizontal | vertical, np.ones((5, 5), np.uint8))
    contours, _ = cv2.findContours(border, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    cards = []
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        if 27 <= w <= 85 and 31 <= h <= 90:
            top_bottom = np.r_[horizontal[y:y + 8, x:x + w], horizontal[y + h - 8:y + h, x:x + w]]
            sides = np.c_[vertical[y:y + h, x:x + 8], vertical[y:y + h, x + w - 8:x + w]]
            if np.any(top_bottom, axis=0).mean() >= 0.55 and np.any(sides, axis=1).mean() >= 0.55:
                cards.append((x + w / 2, y + h / 2))
    return cards[0] if len(cards) == 1 else None


def comparison_icons_visible(image):
    # Both main stat icons stay visible when the previous overlay covers the values.
    width, height = image.size
    layout_width = min(width, height * 16 / 9)
    for y in (.231, .264):
        area = image.crop((round(width - .41 * layout_width), round((y - .012) * height),
                           round(width - .396 * layout_width), round((y + .012) * height)))
        rgb = np.asarray(area.convert("RGB"))
        bright = (rgb.min(axis=2) > 150) & (np.ptp(rgb, axis=2) < 35)
        if bright.mean() < .065:
            return False
    # On a single panel the animated model occupies the comparison area.
    # Stone and metal can light up both icon boxes, but the actual UI has
    # dark separators above, between and below the two rows. Stay clear of
    # the value column, where old score badges may still be visible.
    for y in (.2145, .2475, .281):
        strip = image.crop((round(width - .41 * layout_width), round((y - .003) * height),
                            round(width - .36 * layout_width), round((y + .003) * height)))
        if (np.asarray(strip.convert("L")) > 115).mean() > .10:
            return False
    return True


def _tuning_signature(image):
    # Normalize the left panel to the 1600 × 900 layout. Material tooltips
    # cover the digits, but leave the first characters of each label visible.
    scale = min(image.width / 1600, image.height / 900)
    crop = image.crop((round(166 * scale), round(120 * scale),
                       round(296 * scale), round(460 * scale)))
    pixels = np.asarray(crop.convert("RGB").resize((130, 340), Image.Resampling.BILINEAR))
    gray = cv2.cvtColor(pixels, cv2.COLOR_RGB2GRAY)
    # The gold destination level and XP bar appear before committing materials.
    gold = cv2.inRange(pixels[44:81, 48:], (170, 145, 0), (255, 255, 165))
    # At +25 a solid pale-gold MAX badge sits beside the level. Its edges
    # and the full XP bar otherwise look like a material preview.
    badge = pixels[49:65, 51:87]  # x=217..252, y=169..184 at 900p
    badge_fill = cv2.inRange(badge, (205, 195, 105), (255, 255, 195))
    max_level = cv2.countNonZero(badge_fill) > badge_fill.size // 2
    return TuningSignature(gray[:36, :], gray[45:63, :45], gray[92:, 45:],
                           not max_level and cv2.countNonZero(gold) >= 25)


def material_preview(before, after):
    """Check whether the preview still belongs to the same upgrade."""
    old, new = before.tuning, after.tuning
    if old is None or new is None or min(len(before.stats), len(after.stats)) < 4:
        return False
    # Name and current level sit to the left of the gold preview level.
    for a, b in ((old.name, new.name), (old.level, new.level)):
        bright = a >= 155
        if np.count_nonzero(bright) < 25:
            return False
        changed = (bright | (b >= 155)) & (cv2.absdiff(a, b) >= 45)
        if np.count_nonzero(changed) >= 20:
            return False
    if echo_identity_changed(before, after):
        return False

    # The seven lines are 36 px apart at 900p. Selecting XP brightens
    # "强化至 +N" before the slot is actually unlocked. Compare the shape
    # of each label, not the brightness of the whole column.
    highlighted = False
    for top in range(0, 7 * 36, 36):
        a, b = old.labels[top:top + 32], new.labels[top:top + 32]
        if max(a.max(), b.max()) < 155:
            if top < 72:
                return False
            continue
        if min(np.ptp(a), np.ptp(b)) < 20 or cv2.matchTemplate(a, b, cv2.TM_CCOEFF_NORMED)[0, 0] < .86:
            return False
        if top >= 72 and a.max() < 155 <= b.max():
            highlighted = True
    if new.preview or highlighted:
        return True

    # Hover fades in before a material is selected. Track the old digit
    # strokes, since the tooltip itself can add bright text over them.
    for index in (1, 3):
        baseline = before.stats[index][0]
        current = after.stats[index][0]
        if baseline.shape != current.shape:
            return False
        strokes = baseline >= 155
        visible = np.count_nonzero(strokes)
        dimmed = np.count_nonzero(strokes & (cv2.subtract(baseline, current) >= 25))
        if visible < 30 or dimmed < visible * .6:
            return False
    return True


def echo_panel_signature(image, echo, *, secondary=False):
    width, height = image.size
    label_left, label_right, value_left, value_right = _stat_columns(width, height, echo)
    layout_width = min(width, height * 16 / 9)
    regions = []
    for anchor in echo.anchors:
        top = (anchor.center_y - 0.015) * height
        bottom = (anchor.center_y + 0.015) * height
        end = label_right if anchor.label_right is None else anchor.label_right * width + layout_width * 0.006
        regions.extend(((anchor.left * width, top, end, bottom), (value_left, top, value_right, bottom)))
    if len(echo.sub_rows) < 5:
        # Leave room for a newly unlocked row below the last visible one.
        top = (echo.anchors[-1].center_y + 0.015) * height
        bottom = min(0.83, echo.anchors[-1].center_y + 0.065) * height
        if bottom > top:
            regions.extend(((label_left, top, label_left + layout_width * 0.09, bottom),
                            (value_left, top, value_right, bottom)))
    tuning = label_left < width / 2
    if not tuning:
        # A new selection can occupy the same slot and have identical numbers.
        regions.append((label_left, height * .13, value_right, height * .21))
        regions.append((label_left, height * 0.85, max(label_right, label_left + height * 0.22),
                        height * 0.90))
    title = None
    if echo.title is not None:
        box = echo.title
        title = _text_signature(image, (box.x * width, box.y * height,
                                        box.right * width, (box.y + box.height) * height))
    stats = tuple(_text_signature(image, region, white_text=not tuning and i < len(regions) - 2)
                  for i, region in enumerate(regions))
    if not tuning and echo.context_role_id in ROLE_NOTES:
        # Switching Rover forms can leave the same card and stat rows visible.
        stats += (_text_signature(image, (width/2 + height*.086, height*.042,
                                          width/2 + height*.119, height*.076)),)
    left_count = 0
    if echo.comparison_left is not None:
        left = echo_panel_signature(image, echo.comparison_left, secondary=True)
        left_count = len(left.stats)
        stats += left.stats
    elif echo.comparison_pending:
        # Retry the left column when the obscured text becomes visible.
        stats += (_text_signature(image, (width - .418 * layout_width, height * .13,
                                          width - .23 * layout_width, height * .46)),)
    # In single-panel mode the scanner checks comparison_icons_visible
    # separately. Never include the animated model in the stat signature.
    return PanelSignature(stats, title, None if tuning or secondary else _selected_card(image), left_count,
                          _tuning_signature(image) if tuning and not secondary else None,
                          None if tuning or secondary else equipped_slot(image.crop(slot_bounds(width, height))))


def echo_identity_changed(before, after):
    if before.slot is not None and after.slot is not None and before.slot != after.slot:
        return True
    if before.card is not None and after.card is not None:
        if max(abs(old - new) for old, new in zip(before.card, after.card)) >= 8:
            return True
    if before.title is None or after.title is None:
        return False
    old, old_text = before.title
    new, new_text = after.title
    if old.shape != new.shape:
        return False
    different = cv2.absdiff(old, new) >= 35
    # A bright contour entering the crop adds edges. A changed title also
    # removes a material part of the previous glyphs.
    return (np.count_nonzero(different & old_text & ~new_text) >= 22
            and np.count_nonzero(different & new_text & ~old_text) >= 22)


def echo_panel_changed(before, after):
    # Check bands separately so a changed digit can outweigh a still panel.
    if len(before.stats) != len(after.stats):
        return True
    band = np.ones(10, dtype=np.int32)
    for (old, old_text), (new, new_text) in zip(before.stats, after.stats):
        if old.shape != new.shape:
            return True
        changed = (old_text | new_text) & (cv2.absdiff(old, new) >= 35)
        counts = np.count_nonzero(changed, axis=1)
        if np.convolve(counts, band, mode="valid").max() >= 22:
            return True
    return False


def _mask_stat_columns(panel, width, height, origin, reference):
    label_left, label_right, value_left, value_right = _stat_columns(width, height, reference)
    margin = min(width, height * 16 / 9) * 0.013
    top = round((reference.anchors[0].center_y - 0.025) * height)
    bottom = round((reference.anchors[-1].center_y + 0.065) * height)
    mask = panel.copy()
    draw = ImageDraw.Draw(mask)
    left = round(label_left - margin - origin)
    middle = round(max(label_right, label_left + margin * 10) - origin)
    numbers = round(value_left - origin)
    right = round(value_right - origin)
    for start, end in ((0, left), (middle, numbers), (right, panel.width)):
        if start < end:
            draw.rectangle((start, top, end - 1, bottom), fill="black")
    return mask


class EchoReader:
    slot_changed = None
    _left_cache = None
    fast_enabled = False

    def __init__(self, model=None):
        self.model = model if model is not None else DetailOcr(use_openvino=True, **OCR_OPTIONS)
        self.cells = layout.CellCache(self.model)
        self.previous = {}
        self.layouts = {}
        self.fast_enabled = os.environ.get("WUWA_OCR_FAST", "1") != "0"
        self.fast_hits = self.grid_hits = 0
        self.grid_enabled = os.environ.get("WUWA_OCR_GRID", "1") != "0"
        self.equipped_names = ()
        self.resonator = ResonatorTracker()

    def reset_resonator(self):
        self.resonator.reset()
        self.equipped_names = ()
        self.reset_layouts()

    def reset_layouts(self):
        self._left_cache = None
        if self.fast_enabled:
            self.layouts.clear()

    def use_model(self, model):
        self.model = model
        self.cells = layout.CellCache(model)
        self.previous.clear()
        self.layouts.clear()
        self._left_cache = None

    def read(self, image, *, prefer_tuning=True, reference=None):
        self.visible_left = None
        self.panel_seen = False
        self.roster_seen = False
        if image.mode != "RGB":
            image = image.convert("RGB")
        width, height = image.size

        # The left and right panels anchor to their respective window edges
        # on wider displays. Size their search areas from the 16:9 layout.
        layout_width = min(width, height * 16 / 9)
        right_edge = width - round(layout_width * 0.35)
        portrait = selected_portrait(image)
        header = self._left_header(image, layout_width)
        if header.intersection({"背包", "声骸背包"}):
            if self.resonator.active:
                self.reset_resonator()
        elif (header.intersection({"替换声骸", "声骸替换", "选择声骸"})
              or ("COST" in header and any(re.fullmatch(r"\d+/12", text) for text in header))):
            # The replacement list shows the total alongside the five slots.
            self.resonator.active = True
        else:
            roster = portrait is not None and bool(header.intersection(
                {"共鸣者", "属性", "武器", "声骸", "技能", "共鸣链", "档案"}))
            if not roster and "声骸" in header:
                top = round(height * 0.84)
                actions = image.crop((0, top, round(layout_width * 0.35), round(height * 0.97)))
                labels = {box.text for box in self._read_boxes("resonator-actions", actions, height,
                                                              top=top, scale=max(1, 720 / height))}
                roster = {"替换", "声骸推荐"} <= labels
            if roster:
                self.resonator.observe(image, portrait)
                self.roster_seen = True
                self.equipped_names = ()
                return None

        for tuning in (prefer_tuning, not prefer_tuning):
            if tuning:
                origin = 0
                panel = image.crop((0, 0, round(layout_width * 0.41), round(height * 0.57)))
            else:
                origin = right_edge
                panel = image.crop((right_edge, 0, width, round(height * 0.83)))
            left = side = None
            if not tuning:
                # The normal detail crop includes the neighbouring value column.
                # Split before pairing labels with numbers, even for different levels.
                split = width - round(layout_width * .223)
                start = width - round(layout_width * .43)
                if comparison_icons_visible(image):
                    # Keep title, COST and all possible rows. Ignore animated skills,
                    # equipment badges and the scores outside the panel.
                    detail = image.crop((start, round(height * .10), split, round(height * .51)))
                    key = (image.size, layout.digest(detail))
                    if self._left_cache is not None and self._left_cache[0] == key:
                        left = self._left_cache[1]
                    else:
                        if self.fast_enabled and self.grid_enabled:
                            left = layout.read_grid(image, self.cells, left=True)
                        if left is None:
                            neighbour = image.crop((start, 0, split, panel.height))
                            left = self._read_panel(neighbour, width, height, origin_x=start, tuning=False,
                                                    reference=reference.comparison_left if reference else None,
                                                    side="left")
                        else:
                            self.grid_hits += 1
                        self._left_cache = (key, left) if left is not None else None
                    self.visible_left = left
                    # Never mix neighbouring values into the right panel, even
                    # when the left OCR fails during an animation.
                    side = "right"
                    origin = split
                    panel = image.crop((split, 0, width, panel.height))
            if left is None:
                self._left_cache = None
            key = side or tuning
            end = origin + panel.width
            echo = (layout.reuse(image, self.layouts.get(key), origin, end, self.cells)
                    if self.fast_enabled else None)
            if echo is not None:
                self.fast_hits += 1
                self.panel_seen = True
            elif self.fast_enabled and self.grid_enabled and not tuning:
                echo = layout.read_grid(image, self.cells)
                if echo is not None:
                    self.grid_hits += 1
                    self.panel_seen = True
            if self.slot_changed is not None and self.slot_changed.is_set():
                return None
            if echo is None and reference is not None and tuning == (reference.anchors[0].left < 0.5):
                masked = _mask_stat_columns(panel, width, height, origin, reference)
                echo = self._read_panel(masked, width, height, origin_x=origin, tuning=tuning,
                                        reference=reference, side=side)
            if echo is None or (reference is not None and len(echo.sub_rows) < len(reference.sub_rows)):
                full = self._read_panel(panel, width, height, origin_x=origin, tuning=tuning, side=side)
                if echo is None or (full is not None and len(full.sub_rows) > len(echo.sub_rows)):
                    echo = full
            if self.fast_enabled:
                self.layouts[key] = layout.remember(image, echo, origin, end)
            if echo is None:
                continue
            slot = None
            if not tuning:
                boxes = layout.equipped_badge(image, self.cells) if self.fast_enabled else None
                if boxes is None:
                    badge_top = round(height * 0.76)
                    badge = image.crop((right_edge, badge_top, width, round(height * 0.96)))
                    boxes = self._read_boxes("equipped", badge, height, top=badge_top, scale=1.5)
                self.equipped_names = find_equipped_names(boxes)
                # The highlight stays on the slot even while previewing a replacement.
                if any(box.text in {"卸下", "卸下声骸"} for box in boxes):
                    slot = equipped_slot(image.crop(slot_bounds(width, height)))
                self.resonator.open_slot(self.equipped_names, image, _selected_card, worn=slot is not None)
            return replace(echo, equipped_slot=slot, comparison_left=left, comparison_pending=side == "right" and left is None,
                           equipped_names=self.equipped_names, context_role_id=self.resonator.slot_role)
        self.equipped_names = ()
        return None

    def _left_header(self, image, layout_width):
        header = image.crop((0, 0, round(layout_width * .32), round(image.height * .13)))
        return {box.text for box in self._read_boxes("resonator-header", header, image.height,
                                                     scale=max(1, 720 / image.height))}

    def _read_panel(self, panel, width, height, *, origin_x, tuning, reference=None, side=None, compact_allowed=True):
        if self.slot_changed is not None and self.slot_changed.is_set():
            return None
        # Downsample only the active crop. Keep original pixels for local retries.
        scale = min(1., 1080 / height)
        region = None
        compact = False
        if compact_allowed and not tuning and height >= 650 and self.fast_enabled:
            # Leave the animated model and skill description out of detection.
            # Rebase x into the original panel for anchored row recovery.
            x = max(0, panel.width - round(.223 * min(width, height * 16 / 9)))
            y = round(.105 * height)
            crop = panel.crop((x, y, panel.width, round(.55 * height)))
            boxes = self._read_boxes(("detail", side), crop, height, top=y, scale=scale)
            region = stat_region(boxes, tuning=False)
            if region and region[1] > region[0]:
                compact = True
                if x:
                    boxes = [replace(box, x=(x + box.x * crop.width) / panel.width,
                                     right=(x + box.right * crop.width) / panel.width) for box in boxes]
        if not compact:
            if self.slot_changed is not None and self.slot_changed.is_set():
                return None
            boxes = self._read_boxes(("panel", side or tuning), panel, height, scale=scale)
            region = stat_region(boxes, tuning=tuning)
        if region is None or region[1] <= region[0]:
            return None
        self.panel_seen = True
        echo = find_echo(boxes, tuning=tuning, region=region)
        if reference is not None and (echo is None or len(echo.sub_rows) < len(reference.sub_rows)):
            suspect = missing_stat_lines(boxes, region, reference)
            if 1 <= len(suspect) <= 2:
                recovered = boxes
                for index, anchor in suspect:
                    start = max(0, round(height * (anchor.center_y - 0.017)))
                    end = min(panel.height, round(height * (anchor.center_y + 0.017)))
                    if end <= start:
                        continue
                    sample = panel.crop((0, start, panel.width, end))
                    replacements = self._read_boxes(("stat-row", tuning, index), sample, height,
                                                    top=start, scale=1.5)
                    recovered = [box for box in recovered if not start <= box.center_y * height < end]
                    recovered.extend(replacements)
                reread = find_echo(recovered, tuning=tuning, region=region)
                if reread is not None and (echo is None or len(reread.sub_rows) > len(echo.sub_rows)):
                    echo = reread
        if echo is None or (len(echo.sub_rows) < 5 and not (
                compact and reference is None and layout.confirm_detected(panel, height, echo, self.cells))):
            # Re-read the rows at a larger scale when a separate box was lost.
            top, bottom = region
            start = round(height * (top - 0.01))
            end = min(panel.height, round(height * (bottom + 0.01)))
            stats = panel.crop((0, start, panel.width, end))
            detailed = self._read_boxes(("stats", side or tuning), stats, height, top=start, scale=min(1.5, 1620 / height))
            context = [box for box in boxes if not top <= box.center_y < bottom]
            reread = find_echo(context + detailed, tuning=tuning, region=region)
            if reread is not None and (echo is None or len(reread.sub_rows) > len(echo.sub_rows)):
                echo = reread
            elif reread and len(reread.sub_rows) == len(echo.sub_rows):
                # A second legal tier can disagree with a confident first pass.
                rows = echo.main_rows + echo.sub_rows
                others = reread.main_rows + reread.sub_rows
                conflicts = tuple((i, b, reread.confidences[i]) for i, (a, b) in enumerate(zip(rows, others))
                                  if (a.stat_name, a.value) != (b.stat_name, b.value))
                echo = replace(echo, conflicts=conflicts)
        if echo is None and compact:
            # Detection can straddle a crop edge on a nonstandard layout.
            return self._read_panel(panel, width, height, origin_x=origin_x, tuning=tuning,
                                    reference=reference, side=side, compact_allowed=False)
        if echo is None:
            return None

        # OCR uses the crop's x coordinates. The overlay uses the full client.
        def client_x(x):
            return None if x is None else (origin_x + x * panel.width) / width

        anchors = tuple(replace(anchor, left=client_x(anchor.left), label_right=client_x(anchor.label_right),
                                value_right=client_x(anchor.value_right), value_left=client_x(anchor.value_left)) for anchor in echo.anchors)
        title = echo.title
        if title is not None:
            title = replace(title, x=client_x(title.x), right=client_x(title.right))
        return replace(echo, anchors=anchors, title=title)

    def _read_boxes(self, key, panel, height, *, top=0, scale=1.0):
        signature = (panel.size, height, top, scale, layout.digest(panel))
        previous = self.previous.get(key)
        if previous is not None and previous[0] == signature:
            return previous[1]

        # Uniform backgrounds cannot contain a text edge (e.g. no equipment badge).
        low, high = panel.convert("L").getextrema()
        if high - low < 12:
            self.previous[key] = signature, []
            return []
        sample = panel
        if scale != 1.0:
            size = (round(panel.width * scale), round(panel.height * scale))
            sample = panel.resize(size, Image.Resampling.LANCZOS if scale < 1 else Image.Resampling.BICUBIC)
        bgr = cv2.cvtColor(np.asarray(sample), cv2.COLOR_RGB2BGR)
        started = timings.start()
        if (self.fast_enabled and isinstance(self.model, DetailOcr)
                and isinstance(key, tuple) and key[0] in ("detail", "stats")):
            polygons, texts = self.model.detect_panel(bgr, self.cells)
        else:
            polygons, texts = self.model(bgr, cls=False)
        timings.end("full_detection_and_recognition", started)
        boxes = []
        if polygons is not None:
            y_scale = panel.height / sample.height / height
            for points, (text, confidence) in zip(polygons, texts):
                if confidence < 0.60:
                    continue
                xs, ys = zip(*points)
                boxes.append(TextBox(
                    clean(text), min(xs) / sample.width, top / height + min(ys) * y_scale,
                    max(xs) / sample.width, (max(ys) - min(ys)) * y_scale, float(confidence),
                ))
        self.previous[key] = signature, boxes
        return boxes
