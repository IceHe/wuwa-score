"""Match the selected portrait on the Resonator's Echo overview."""

from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from .scoring import role_for_equipped_names


_HEIGHT = 768
_STRIP_WIDTH = 115
_RING_Y, _RING_X = np.indices((88, 88)) - 44
_RING_RADIUS = np.hypot(_RING_X, _RING_Y)
_RING = (32 < _RING_RADIUS) & (_RING_RADIUS < 45)
_UPPER_RIGHT = (_RING & (_RING_X > 0) & (_RING_Y < 0)).astype(np.float32)
_LOWER_LEFT = (_RING & (_RING_X < 0) & (_RING_Y > 0)).astype(np.float32)


@lru_cache(maxsize=1)
def portrait_fingerprints():
    with np.load(Path(__file__).with_name("echo_portrait_fingerprints.npz"), allow_pickle=False) as data:
        return tuple((str(role), texture.astype(np.float32), mask) for role, texture, mask in
                     zip(data["role_ids"], data["textures"], data["masks"]))


def selected_portrait(image):
    width, height = image.size
    strip_width = round(_STRIP_WIDTH * height / _HEIGHT)
    if not 0 < strip_width < width:
        return None
    strip = image.crop((width - strip_width, 0, width, height))
    strip = cv2.resize(np.asarray(strip), (_STRIP_WIDTH, _HEIGHT), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(strip, cv2.COLOR_RGB2GRAY)
    circles = cv2.HoughCircles(cv2.medianBlur(gray, 5), cv2.HOUGH_GRADIENT, 1.2, 65,
                              param1=80, param2=19, minRadius=27, maxRadius=36)
    if circles is None:
        return None

    red, green, blue = cv2.split(strip)
    gold = ((red > 125) & (green > 105) & (red > green * .985) & (green > blue * 1.2)).astype(np.float32)
    selection = np.minimum(
        cv2.filter2D(gold, -1, _UPPER_RIGHT, borderType=cv2.BORDER_CONSTANT),
        cv2.filter2D(gold, -1, _LOWER_LEFT, borderType=cv2.BORDER_CONSTANT),
    )
    candidates = []
    for x, y, _ in np.rint(circles[0]).astype(int):
        if not (28 <= x <= 62 and 85 <= y <= 679):
            continue
        # Small radius/center changes are common when the capture is resized.
        strength = round(float(selection[y - 7:y + 8, x - 7:x + 8].max()))
        if strength >= 14:
            candidates.append((strength, x, y))
    candidates.sort(reverse=True)
    if not candidates or (len(candidates) > 1 and candidates[0][0] < candidates[1][0] + 10):
        return None
    _, x, y = candidates[0]
    return gray[y - 28:y + 28, x - 28:x + 28]


def _texture_score(texture, reference, mask, side):
    reference = cv2.resize(reference, (side, side), interpolation=cv2.INTER_LINEAR)
    mask = cv2.resize(mask, (side, side), interpolation=cv2.INTER_NEAREST)
    response = cv2.matchTemplate(texture, reference, cv2.TM_CCOEFF_NORMED, mask=mask)
    return float(np.max(np.where(np.isfinite(response), response, -1)))


def _portrait_scores(portrait):
    texture = portrait.astype(np.float32)
    texture -= cv2.GaussianBlur(texture, (0, 0), 2)
    return sorted((
        (max(_texture_score(texture, reference, mask, side) for side in (29, 32, 35, 38, 41)), role)
        for role, reference, mask in portrait_fingerprints()
    ), reverse=True)


def _head_sample(image):
    width, height = image.size
    crop = image.crop((round(width * .43), round(height * .13), round(width * .57), round(height * .36)))
    return np.asarray(crop.convert("L").resize((48, 48), Image.Resampling.BOX))


class ResonatorTracker:
    def __init__(self):
        self.heads = {}
        self.reset()

    def reset(self):
        self.role = None
        self.matches = 0
        self.active = False
        self.slot_role = None

    def observe(self, image, portrait):
        self.active = True
        role, strong = self._identify(image, portrait) if portrait is not None else (None, False)
        self.matches = self.matches + 1 if role is not None and role == self.role else int(role is not None)
        self.role = role
        # Keep the selected character through missing portraits and animations.
        if self.confirmed:
            self.slot_role = self.confirmed
        if self.matches >= 3 and strong:
            head = _head_sample(image)
            if head.std() >= 10:
                self.heads[role] = head

    @property
    def confirmed(self):
        return self.role if self.matches >= 2 else None

    def open_slot(self, names):
        # Only the first known wearer can fill a missed Resonator selection.
        # In the backpack the wearer belongs solely to the current Echo.
        if self.active and self.slot_role is None:
            self.slot_role = role_for_equipped_names(names)
        return self.slot_role

    def _identify(self, image, portrait):
        ranked = _portrait_scores(portrait)
        if not ranked:
            return None, False
        score, role = ranked[0]
        runner_up = ranked[1][0] if len(ranked) > 1 else 0
        if score >= .57 and score - runner_up >= .16:
            return role, True
        # The animated model can confirm a known portrait with a weaker match.
        if score >= .49 and score - runner_up >= .05 and role in self.heads:
            response = cv2.matchTemplate(_head_sample(image), self.heads[role], cv2.TM_CCOEFF_NORMED)
            if response[0, 0] >= .94:
                return role, False
        return None, False
