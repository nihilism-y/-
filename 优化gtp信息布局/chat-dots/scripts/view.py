"""Draw round navigation marks and previews for attached files."""
from functools import lru_cache
from pathlib import Path
import os

from PIL import Image, ImageDraw, ImageFont

from history import preview

KEY = "#ff00fe"
MUTED, ACCENT = "#62707d", "#087d70"
BORDER, PAPER = "#d9e1e5", "#ffffff"


@lru_cache(maxsize=32)
def font(size, bold=False):
    folder = Path(os.environ["WINDIR"]) / "Fonts"
    return ImageFont.truetype(str(folder / ("msyhbd.ttc" if bold else "msyh.ttc")), size)


def panel(width, height, radius):
    image = Image.new("RGB", (width, height), KEY)
    canvas = ImageDraw.Draw(image)
    canvas.rounded_rectangle((0, 0, width - 1, height - 1), radius, fill=PAPER, outline=BORDER)
    return image, canvas


def rail(markers, attachments, hovered, reading=None):
    """Paint over just the strokes. The rest of the window is color-key transparent."""
    pitch = markers.pitch
    radius = min(pitch * .315, markers.size * .62)
    pad = round(pitch / 2) + 2
    center = pad + markers.size / 2
    x = markers.x - pad
    y = markers.rows[0] - pad
    width = pad + round(markers.size * 3.9)
    height = markers.rows[-1] - y + pad + 1
    image = Image.new("RGB", (width, height), KEY)
    light = markers.background[1] > 130
    normal = "#adadad" if light else "#a0a0a0"
    attachment = "#df4141" if light else "#ff6969"
    current = "#16a05b" if light else "#40cf80"
    for i, cy in enumerate(markers.rows):
        distance = abs(hovered - i) if hovered is not None else 10
        r = radius * {0: 1.38, 1: 1.15, 2: 1.05}.get(distance, 1)
        color = attachment if i in attachments else normal
        if i == reading:
            color = current
        # Cover the expanded hover stroke and its two neighbors as well.
        half = round(min(pitch * .49, max(r + 1.5, markers.size * .35)))
        factor = 4
        patch = Image.new("RGB", (width * factor, (2*half+1) * factor), markers.background)
        pen = ImageDraw.Draw(patch)
        cx, mid = center * factor, (half + .5) * factor
        size = r * factor
        pen.ellipse((cx-size, mid-size, cx+size-1, mid+size-1), fill=color)
        patch = patch.resize((width, 2*half+1), Image.Resampling.LANCZOS)
        image.paste(patch, (0, cy-y-half))
        # Retain a single native edge pixel to check alignment without flicker.
        image.putpixel((pad, cy-y), (255, 0, 254))
    return image, x, y


def wrap(text, face, width):
    for paragraph in text.expandtabs(4).split("\n"):
        if not paragraph:
            yield ""
        while paragraph:
            low, high = 1, min(len(paragraph), 512)
            while low < high:
                end = (high + low + 1) // 2
                if face.getlength(paragraph[:end]) <= width:
                    low = end
                else:
                    high = end - 1
            # Keep closing punctuation together with the preceding characters.
            if low > 2 and len(paragraph) > low and paragraph[low] in "。！？：；，、）》」】,.!?)]":
                low -= 2
            yield paragraph[:low]
            paragraph = paragraph[low:]


class Card:
    def __init__(self, turn, number, total, scale, width, available):
        self.scale = scale
        p = self.px
        self.width = width
        self.number = f"{number} / {total}"
        self.time = turn.time
        self.top = p(51)
        self.bottom = p(15)
        self.blocks = []
        margin = p(17)
        width -= margin * 2
        y = 0

        def add_text(value, size, color, bold=False):
            nonlocal y
            face = font(p(size), bold)
            for line in wrap(value, face, width):
                self.blocks.append((y, line, face, color))
                y += p(size + 8)

        for file in turn.files:
            if y:
                y += p(10)
            name = file.name
            if name.startswith("codex-clipboard-"):
                name = "剪贴板图片" + Path(name).suffix
            add_text(name, 13, ACCENT, True)
            item = preview(file, width, min(p(245), max(p(80), available - p(145))))
            y += p(4)
            if isinstance(item, Image.Image):
                self.blocks.append((y, item, None, None))
                y += item.height
            else:
                add_text(item, 13, MUTED)
        if y + self.top + self.bottom > available:
            self.bottom = p(33)
        self.height = min(y + self.top + self.bottom, available)
        self.viewport = self.height - self.top - self.bottom
        self.max_offset = max(0, y - self.viewport)

    def px(self, value):
        return round(value * self.scale)

    def render(self, offset=0):
        p = self.px
        w, h = self.width, self.height
        body = Image.new("RGB", (w - 2*p(17), self.viewport), PAPER)
        draw = ImageDraw.Draw(body)
        for y, value, face, color in self.blocks:
            y -= offset
            if y >= self.viewport:
                break
            if face is None:
                if y + value.height > 0:
                    x = (body.width - value.width) // 2
                    body.paste(value, (x, y), value if value.mode == "RGBA" else None)
            elif y + p(23) > 0:
                draw.text((0, y + p(2)), value, fill=color, font=face)
        card, pen = panel(w, h, p(15))
        card.paste(body, (p(17), self.top))
        pen.ellipse((p(17), p(12), p(40), p(35)), fill="#def5ee")
        pen.text((p(28.5), p(23)), "你", fill=ACCENT, font=font(p(12), True), anchor="mm")
        pen.text((p(49), p(23)), self.time, fill=MUTED, font=font(p(12)), anchor="lm")
        pen.text((w - p(17), p(23)), self.number, fill=MUTED, font=font(p(12), True), anchor="rm")
        if self.max_offset:
            length = max(p(14), round(self.viewport ** 2 / (self.viewport + self.max_offset)))
            pos = self.top + round((self.viewport - length) * offset / self.max_offset)
            pen.rounded_rectangle((w-p(9), pos, w-p(5), pos+length), p(2), fill="#adbec5")
        if self.max_offset:
            pen.text((p(17), h-p(17)), "滚动查看更多附件内容", fill=MUTED, font=font(p(11)), anchor="lm")
        return card

