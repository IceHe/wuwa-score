"""Optional recognition for the right-hand Echo inventory panel."""
import re
from functools import lru_cache

from .recognition import normalize_echo_name


@lru_cache(maxsize=1)
def _reader():
    import ctypes
    import sys
    if sys.platform == "win32":
        kernel = ctypes.windll.kernel32
        kernel.SetThreadPriority(kernel.GetCurrentThread(), -1)
    from .ocr import EchoReader
    return EchoReader()


def read_details(frame, *, reader=None):
    import cv2
    import numpy as np

    if reader is None:
        reader = _reader()
    width, height = frame.size
    unit = min(width, height * 16 / 9)

    def crop(start, end, right):
        return frame.crop((width - round(.22 * unit), round(start * height),
                           width - round(right * unit), round(end * height)))

    title = crop(.133, .171, .081)
    pixels = np.asarray(title)
    red, green, blue = cv2.split(pixels)
    gold = (red > 165) & (green > 140) & (cv2.subtract(red, blue) > 36)
    columns = np.flatnonzero(gold.sum(axis=0) > 1)
    name = ""
    if columns.size:
        end = columns[-1] + round(.004 * unit)
        result = reader.model.text_recognizer([cv2.cvtColor(pixels[:, :end], cv2.COLOR_RGB2BGR)])
        if result and result[0][1] >= .8:
            name = normalize_echo_name(result[0][0].strip(" .·"))
            if not re.fullmatch(r"[一-鿿·（）A-Za-z0-9]+", name):
                name = ""

    boxes = reader._read_boxes("set", crop(.36, .88, .031), height)
    for heading in boxes:
        if heading.text != "合鸣效果":
            continue
        for box in sorted(boxes, key=lambda row: row.y):
            if not heading.y + .018 < box.y < heading.y + .05 or box.x > .19:
                continue
            group = re.split(r"[(（]", box.text)[0].strip("·•✓✔,， ")
            if re.fullmatch(r"[一-鿿·]{2,12}", group):
                return name, group
    return name, ""
