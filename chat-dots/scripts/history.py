"""Read user turns from one local Codex session. No network or text cache."""
from __future__ import annotations

import base64
import io
import json
import os
import re
import sqlite3
import zipfile
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from itertools import groupby
from pathlib import Path
from xml.etree import ElementTree

from PIL import Image, ImageOps

CODEX_DIR = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
ROUTE_DB = CODEX_DIR / ".codex-global-state.sqlite"


def current_thread():
    """Read the desktop's local conversation route without enumerating chats."""
    if not ROUTE_DB.is_file():
        return None
    try:
        with closing(sqlite3.connect(ROUTE_DB.as_uri() + "?mode=ro", uri=True, timeout=.03)) as db:
            rows = db.execute(
                "SELECT value FROM settings WHERE key = 'desktop-last-route-v1' "
                "AND scope LIKE 'electron-owner-atoms:%'"
            ).fetchall()
        if len(rows) != 1:
            return None
        saved = json.loads(rows[0][0])
        route = saved if isinstance(saved, str) else saved.get("route", "")
        match = re.fullmatch(r"/local/([0-9a-fA-F-]{36})/?(?:[?#].*)?", route)
        return match.group(1) if match else None
    except (sqlite3.Error, ValueError, TypeError, AttributeError, OSError):
        return None


@dataclass
class Attachment:
    name: str
    path: Path | None = None
    inline: str | None = None


@dataclass
class Turn:
    text: str
    files: list[Attachment]
    time: str
    group: str | None = None


def session_path(thread_id):
    if not re.fullmatch(r"[0-9a-fA-F-]{36}", thread_id):
        raise ValueError("请从有本地记录的对话中启动圆点。")
    folder = CODEX_DIR / "sessions"
    pattern = f"*-{thread_id}.jsonl"
    # New thread identifiers contain the creation time. Prefer a single day lookup.
    stamp = int(thread_id.replace("-", "")[:12], 16)
    if 1_500_000_000_000 < stamp < 4_000_000_000_000:
        day = datetime.fromtimestamp(stamp / 1000).strftime("%Y/%m/%d")
        match = next((folder / day).glob(pattern), None)
        if match:
            return match
    match = next(folder.rglob(pattern), None)
    if not match:
        raise FileNotFoundError("当前对话没有可读取的本地记录。")
    return match


def make_turn(parts, timestamp):
    text = []
    files = []
    embedded = []
    for part in parts:
        kind = part.get("type")
        if kind == "input_image":
            url = part.get("image_url", "")
            if url.startswith("data:image/"):
                embedded.append(url)
        if kind not in ("input_text", "text"):
            continue
        body = part.get("text", "").strip()
        if body.startswith(("<environment_context>", "<turn_aborted>", "<image ", "</image>",
                            "<external_codex_apps_open_page",
                            "<skill>", "<permissions instructions>", "<subagent_notification>")):
            continue
        if body.startswith("# Files mentioned by the user:") and "## My request:" in body:
            header, body = body.split("## My request:", 1)
            for name, location in re.findall(r"^## (.+?): (.+)$", header, re.M):
                path = Path(location.strip())
                local = re.match(r"^[a-zA-Z]:[\\/]", str(path)) and path.name == name
                files.append(Attachment(name, path if local else None))
        if body.strip():
            text.append(body.strip())

    pictures = [f for f in files if Path(f.name).suffix.lower() in PICTURES]
    for index, data in enumerate(embedded):
        if index < len(pictures):
            pictures[index].inline = data
        else:
            files.append(Attachment("图片 " + str(index + 1), inline=data))
    if not (text or files):
        return None
    stamp = datetime.fromisoformat(timestamp.replace("Z", "+00:00")).astimezone()
    return Turn("\n".join(text), files, stamp.strftime("%m/%d  %H:%M"))


class History:
    def __init__(self, path):
        self.path = path
        self.offset = 0
        self.turns = []
        self.group = None
        self.thread_id = path.stem[-36:]

    def for_markers(self, count):
        """Use a column per message or per nonempty turn, never stretch to fit."""
        if len(self.turns) == count:
            return self.turns
        grouped = []
        for key, entries in groupby(self.turns, lambda t: t.group):
            messages = list(entries)
            if not key or len(messages) == 1:
                grouped.extend(messages)
            else:
                grouped.append(Turn("\n".join(m.text for m in messages if m.text),
                                    [f for m in messages for f in m.files],
                                    messages[0].time, key))
        return grouped if len(grouped) == count else []

    def resolve_moved_files(self):
        """Try a unique, same-named folder already referenced by this conversation."""
        documents = [f for turn in self.turns for f in turn.files if f.path and not f.inline]
        folders = {f.path.parent for f in documents if f.path.parent.is_dir()}
        for file in documents:
            if file.path.parent in folders:
                continue
            candidates = [d / file.name for d in folders if d.name == file.path.parent.name
                          and (d / file.name).is_file()]
            if len(candidates) == 1:
                file.path = candidates[0]

    def refresh(self):
        size = self.path.stat().st_size
        if size == self.offset:
            return False
        original = len(self.turns)
        reset = size < self.offset
        if reset:
            self.offset = 0
            self.turns.clear()
            self.group = None
        with self.path.open("rb") as stream:
            stream.seek(self.offset)
            while line := stream.readline():
                if not line.endswith(b"\n"):
                    break  # The client may still be appending the current record.
                self.offset = stream.tell()
                if b'"task_started"' not in line and (b'"response_item"' not in line or b'"user"' not in line):
                    continue
                try:
                    row = json.loads(line)
                    entry = row["payload"]
                    if row["type"] == "event_msg" and entry.get("type") == "task_started":
                        self.group = entry.get("turn_id")
                    if row["type"] == "response_item" and entry.get("role") == "user":
                        turn = make_turn(entry["content"], row["timestamp"])
                        if turn:
                            turn.group = self.group
                            self.turns.append(turn)
                except (ValueError, KeyError, TypeError, AttributeError):
                    continue
        changed = reset or original != len(self.turns)
        if changed:
            self.resolve_moved_files()
        return changed


PICTURES = {".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".png", ".tif", ".tiff", ".avif"}
PLAIN = {".md", ".txt", ".csv", ".tsv", ".py", ".html", ".json", ".log", ".tex"}


def office_text(path):
    """Read only small XML parts, never run Office or expand a whole archive."""
    with zipfile.ZipFile(path) as archive:
        def part(name):
            if archive.getinfo(name).file_size > 5_000_000:
                raise ValueError("large XML")
            return ElementTree.fromstring(archive.read(name))

        if path.suffix.lower() == ".xlsx":
            shared = []
            if "xl/sharedStrings.xml" in archive.namelist():
                shared = ["".join(item.itertext()) for item in part("xl/sharedStrings.xml")]
            sheet = part("xl/worksheets/sheet1.xml")
            rows = []
            for row in sheet.findall(".//{*}row")[:6]:
                values = []
                for cell in row.findall("{*}c")[:6]:
                    value = cell.findtext("{*}v") or "".join(cell.itertext())
                    if cell.get("t") == "s" and value.isdigit():
                        value = shared[int(value)]
                    values.append(value[:48])
                rows.append("  ·  ".join(values))
            return "\n".join(rows)
        name = "word/document.xml" if path.suffix.lower() == ".docx" else "ppt/slides/slide1.xml"
        root = part(name)
        lines = ["".join(t.text or "" for t in p.findall(".//{*}t")) for p in root.findall(".//{*}p")[:24]]
        return "\n".join(line for line in lines if line)


def preview(file, width, height):
    """Return a thumbnail, a short excerpt, or an explanation for this attachment."""
    try:
        path = file.path
        ext = Path(file.name).suffix.lower()
        if file.inline or ext in PICTURES:
            source = io.BytesIO(base64.b64decode(file.inline.split(",", 1)[1])) if file.inline else path
            if not source:
                return "仅有附件名称"
            with Image.open(source) as image:
                if image.width * image.height > 45_000_000:
                    return "原图较大，已省略缩略图"
                image.thumbnail((width, height), Image.Resampling.LANCZOS)
                return ImageOps.exif_transpose(image).convert("RGBA")
        if not path or not path.is_file():
            return "本机找不到原文件"
        if ext == ".pdf":
            import pymupdf
            with pymupdf.open(path) as pdf:
                page = pdf[0]
                zoom = min(width / page.rect.width, height / page.rect.height, 2)
                pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csRGB)
                return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        if ext in PLAIN:
            with path.open("rb") as stream:
                raw = stream.read(4096)
            content = raw.decode("utf-8-sig", errors="replace")
        elif ext in (".docx", ".pptx", ".xlsx"):
            content = office_text(path)
        else:
            return "仅预览文件名"
        content = content.strip()
        return (content[:420] + ("…" if len(content) > 420 else "")) or "没有可预览的文字"
    except Exception:
        return "暂时无法预览此附件"

