"""Match the selected portrait on the Resonator's Echo overview."""

from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from .scoring import role_for_equipped_names
from .template_aliases import ROLE_NOTES


# Columns of rover_icons.npz: Havoc, Aero, Electro, Spectro.
ROVERS = {"男漂": ("1605", "1406", "1309", "1501"),
          "女漂": ("1604", "1408", "1310", "1502")}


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


@lru_cache(maxsize=1)
def _icons():
    with np.load(Path(__file__).with_name("rover_icons.npz"), allow_pickle=False) as data:
        return dict(data)


def _crop(image, x, y, radius):
    # Coordinates in the 900p reference layout.
    scale = image.height / 900
    bounds = tuple(round(v * scale) for v in (x-radius, y-radius, x+radius, y+radius))
    return image.crop(bounds).resize((2*radius, 2*radius), Image.Resampling.BILINEAR)


def _icon(image, x, y, kind):
    icons = _icons()[kind]
    sample = np.asarray(_crop(image, x, y, icons.shape[1] // 2 + 5))
    ranked = sorted((cv2.matchTemplate(sample, icon, cv2.TM_CCOEFF_NORMED).max(), i)
                    for i, icon in enumerate(icons))
    score, index = ranked[-1]
    if score >= .62 and score - ranked[-2][0] >= .12:
        return index
    return None


def _small_rover(image, x, y):
    portrait = _crop(image, x, y, 11).convert("L").resize((56, 56))
    texture = np.asarray(portrait, dtype=np.float32)
    texture -= cv2.GaussianBlur(texture, (0, 0), 2)
    for role, reference, mask in portrait_fingerprints():
        if role in ("1605", "1604") and any(
                _texture_score(texture, reference, mask, side) >= .55 for side in (35, 38, 41, 32, 29)):
            return ROLE_NOTES[role]
    return None


def _wearer(image, card):
    if card is not None:
        # Card centres are relative to the list crop at 450p, starting at 11% height.
        x, y = card[0]*2 - 34, card[1]*2 + 55
        rover = _small_rover(image, x, y)
        if rover:
            return rover, _icon(image, x, y+24, "attribute")
    return _small_rover(image, image.width * 900 / image.height - 328, 794), None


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
        self.rover = None
        self.pending_role = None

    def observe(self, image, portrait):
        self.active = True
        role, strong = self._identify(image, portrait) if portrait is not None else (None, False)
        self.matches = self.matches + 1 if role is not None and role == self.role else int(role is not None)
        self.role = role
        # Keep the selected character through missing portraits and animations.
        if self.confirmed:
            if self.confirmed in ROVERS:
                if self.rover != self.confirmed:
                    self.slot_role = None
                self.rover = self.confirmed
            else:
                self.rover = None
                self.slot_role = self.confirmed
            self.pending_role = None
        if self.matches >= 3 and strong:
            head = _head_sample(image)
            if head.std() >= 10:
                self.heads[role] = head

    @property
    def confirmed(self):
        return self.role if self.matches >= 2 else None

    def open_slot(self, names, image, selected_card, *, worn=False):
        # A backpack selection never locks the next card to this wearer.
        role = role_for_equipped_names(names)
        if not self.active:
            self.slot_role = self.rover = self.pending_role = None
        elif worn and role and role != self.slot_role:
            # A highlighted slot with 卸下 belongs to the selected character.
            # This can recover a roster change missed during a fast transition.
            self.reset()
            self.active = True
            self.slot_role = role
            return role
        elif self.slot_role and not self.rover:
            return self.slot_role

        if role and not self.rover:
            if self.active:
                self.slot_role = role
            return self.slot_role

        index = None
        if self.active and self.rover:
            index = _icon(image, image.width * 450 / image.height + 92, 53, "recommendation")
        if index is None:
            wearer, attribute = _wearer(image, selected_card(image))
            if not wearer or (self.rover and wearer != self.rover):
                self.pending_role = None
                return self.slot_role
            self.rover = wearer
            if self.active:
                index = _icon(image, image.width * 450 / image.height + 92, 53, "recommendation")
            if index is None:
                index = attribute

        candidate = ROVERS[self.rover][index] if index is not None else None
        if candidate and self.slot_role and candidate != self.slot_role and candidate != self.pending_role:
            self.pending_role = candidate
        else:
            self.pending_role = None
            if candidate:
                self.slot_role = candidate
        return self.slot_role

    def _identify(self, image, portrait):
        # The four forms share one portrait per gender. Count each only once.
        scores = {}
        for score, role in _portrait_scores(portrait):
            scores.setdefault(ROLE_NOTES.get(role, role), score)
        ranked = sorted(((score, role) for role, score in scores.items()), reverse=True)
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
