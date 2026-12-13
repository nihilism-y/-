"""Locate a vertical run of matching dashes for a passive, click-through skin."""
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
from statistics import median

import numpy as np


@dataclass(frozen=True)
class Markers:
    x: int
    rows: tuple[int, ...]
    size: int
    background: tuple[int, int, int]
    color: tuple[int, int, int]

    @property
    def pitch(self):
        return (self.rows[-1] - self.rows[0]) / (len(self.rows) - 1)


def find_markers(pixels, expected=None, origin=(0, 0)):
    """Match the repeated left edge, spacing and stroke widths in the supplied sample."""
    if pixels is None or pixels.shape[1] < 10:
        return None
    # Sample one channel first. Validate color and background only at candidate rows.
    green = pixels[:, :, 1]
    left = green[:, :-1]
    right = green[:, 1:]
    # The native reading mark has stronger contrast than the other dashes.
    # It can be the first, middle or last stroke. Omitting it shifts file previews.
    starts = ((left >= 238) & (right >= 78) & (right <= 225)) | (
        (left <= 52) & (right >= 56) & (right <= 205))
    hits = np.count_nonzero(starts, axis=0)
    best = None
    best_score = 0
    minimum = min(5, max(3, (expected or 5) - 1))
    for edge in np.flatnonzero(hits >= 2 * minimum):
        x = int(edge + 1)
        if x + 5 >= green.shape[1]:
            continue
        ys = np.flatnonzero(starts[:, edge])
        groups = np.split(ys, np.flatnonzero(np.diff(ys) > 1) + 1)
        strokes = []
        for group in groups:
            if not 1 <= len(group) <= 8:
                continue
            y = int((group[0] + group[-1]) // 2)
            fg = pixels[y, x, :3].astype(int)
            bg = pixels[y, x - 1, :3].astype(int)
            if np.ptp(fg) > 12 or abs(fg[1] - bg[1]) < 18:
                continue
            segment = green[y, x:x+90].astype(int)
            end = np.flatnonzero(np.abs(segment - fg[1]) > 4)
            if not len(end) or not 5 <= end[0] <= 86:
                continue
            if min(abs(segment[end[0]:end[0]+2] - bg[1])) > 12:
                continue
            strokes.append((y, int(end[0]), tuple(map(int, fg)), tuple(map(int, bg))))
        if len(strokes) < minimum:
            continue
        # Consecutive center-to-center distances alternate by a pixel at fractional zoom.
        run = []
        for stroke in strokes + [None]:
            if run and stroke:
                delta = stroke[0] - run[-1][0]
                spacing = (run[-1][0] - run[0][0]) / max(1, len(run)-1)
                if 5 <= delta <= 44 and (len(run) == 1 or abs(delta - spacing) <= 1.55):
                    run.append(stroke)
                    continue
            if len(run) >= minimum:
                size = int(median(s[1] for s in run))
                regular = sum(abs(s[1] - size) <= 1 for s in run)
                score = regular + (8 if expected == len(run) else 0)
                if regular >= len(run) * .55 and score > best_score:
                    typical = sorted(run, key=lambda s: s[2][1])[len(run) // 2]
                    best = Markers(x + origin[0], tuple(s[0] + origin[1] for s in run),
                                   size, typical[3], typical[2])
                    best_score = score
            run = [stroke] if stroke else []
    return best


# Read the visible paint colors in the requested rectangle, without capturing other
# monitors or saving any image. After alignment only a narrow vertical strip is used.
gdi = ctypes.WinDLL("gdi32")
user = ctypes.WinDLL("user32")
handle = wintypes.HANDLE
user.GetDC.argtypes = [wintypes.HWND]
user.GetDC.restype = handle
user.ReleaseDC.argtypes = [wintypes.HWND, handle]
gdi.CreateCompatibleDC.argtypes = [handle]
gdi.CreateCompatibleDC.restype = handle
gdi.CreateDIBSection.argtypes = [handle, ctypes.c_void_p, wintypes.UINT,
                                ctypes.POINTER(ctypes.c_void_p), handle, wintypes.DWORD]
gdi.CreateDIBSection.restype = handle
gdi.SelectObject.argtypes = [handle, handle]
gdi.SelectObject.restype = handle
gdi.DeleteDC.argtypes = [handle]
gdi.DeleteObject.argtypes = [handle]
gdi.BitBlt.argtypes = [handle, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                       handle, ctypes.c_int, ctypes.c_int, wintypes.DWORD]


def sample(bounds):
    x, y, right, bottom = bounds
    width, height = right - x, bottom - y
    if width < 1 or height < 1:
        return None
    desktop = user.GetDC(None)
    memory = gdi.CreateCompatibleDC(desktop)
    # Top-down 32-bit DIB. Desktop composition can include the skin itself.
    info = (ctypes.c_int32 * 10)(40, width, -height, 0x00200001)
    ptr = ctypes.c_void_p()
    bitmap = gdi.CreateDIBSection(desktop, info, 0, ctypes.byref(ptr), None, 0)
    saved = gdi.SelectObject(memory, bitmap) if bitmap else None
    try:
        if saved and gdi.BitBlt(memory, 0, 0, width, height, desktop, x, y, 0x00CC0020):
            gdi.GdiFlush()
            array = (ctypes.c_uint8 * (height * width * 4)).from_address(ptr.value)
            return np.ctypeslib.as_array(array).reshape(height, width, 4)[:, :, 2::-1].copy()
    finally:
        if saved:
            gdi.SelectObject(memory, saved)
        if bitmap:
            gdi.DeleteObject(bitmap)
        gdi.DeleteDC(memory)
        user.ReleaseDC(None, desktop)


def read_rail_state(marks):
    """Read just the exposed pixels at the start of each underlying stroke."""
    first, last = marks.rows[0], marks.rows[-1]
    margin = round(marks.pitch)
    column = sample((marks.x, first-margin, marks.x+1, last+margin+1))
    if column is None:
        return False, None
    values = column[:, 0, 1].astype(int)
    positions = np.asarray(marks.rows) - first + margin
    # Positive differences mean higher contrast on both light and dark themes.
    direction = 1 if marks.background[1] > marks.color[1] else -1
    contrast = (marks.color[1] - values) * direction
    strengths = contrast[positions]
    allowed = max(1, len(positions) // 8)
    aligned = (np.count_nonzero(np.abs(strengths) >= 15) <= allowed
               and not (abs(contrast[0]) < 15 and abs(contrast[-1]) < 15))
    if not aligned:
        return False, None
    index = int(np.argmax(strengths))
    return True, index if strengths[index] >= 30 else None


def clipped_edges(marks):
    """The scrolling rail fades just the ends that have more messages beyond them."""
    first, last = marks.rows[0], marks.rows[-1]
    margin = round(marks.pitch * 3)
    pixels = sample((marks.x, first-margin, marks.x+1, last+margin+1))
    if pixels is None:
        return False, False
    bg = marks.background[1]
    normal = abs(bg - marks.color[1])
    contrast = np.abs(pixels[:, 0, 1].astype(int) - bg)

    def faded(values):
        # A partly transparent dash may be too faint for the main locator.
        for i in range(1, 4):
            y = margin - round(i * marks.pitch)
            strength = max(values[max(0, y-1):y+2])
            if 2 <= strength < normal - 3:
                return True
        return 2 <= values[margin] < normal - 3

    return bool(faded(contrast)), bool(faded(contrast[::-1]))


def locate(rect, expected):
    left, top, right, bottom = rect
    right = min(right, left + round((right - left) * .58) + 85)
    bounds = left, top, right, bottom
    return find_markers(sample(bounds), expected, (left, top))

