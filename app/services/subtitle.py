"""Subtitle timing (from TTS word boundaries) and rendering to transparent PNGs.

Rendering subtitles ourselves with Pillow keeps the video step independent of
ffmpeg's libass/fontconfig setup, which differs a lot between systems.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from app import config
from app.services.voice import Word, sentences

FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/noto/NotoSans-Bold.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
]


@dataclass
class Line:
    text: str
    start: float
    end: float


def _is_cjk(text: str) -> bool:
    return any(unicodedata.east_asian_width(c) in ("W", "F") for c in text)


def _norm(token: str) -> str:
    return re.sub(r"[^\w]", "", token.lower())


def lines_from_words(words: list[Word], script: str, max_chars: int) -> list[Line]:
    """Group spoken words into subtitle lines, restoring punctuation from the script."""
    if not words:
        return []
    cjk = _is_cjk(script)
    sep = "" if cjk else " "
    script_tokens = script.split() if not cjk else []
    ti = 0
    lines: list[Line] = []
    buf: list[str] = []
    start = words[0].start
    for i, word in enumerate(words):
        token = word.text
        ends_sentence = False
        # Find this word in the script (look a few tokens ahead) to recover punctuation.
        for j in range(ti, min(ti + 4, len(script_tokens))):
            if _norm(script_tokens[j]) == _norm(word.text):
                token = script_tokens[j]
                ti = j + 1
                break
        if re.search(r"[.!?,;:。！？，；：]$", token):
            ends_sentence = True
        buf.append(token)
        text = sep.join(buf)
        nxt = words[i + 1] if i + 1 < len(words) else None
        too_long = nxt is not None and len(text) + len(nxt.text) + 1 > max_chars
        pause = nxt is not None and nxt.start - word.end > 0.35
        if nxt is None or ends_sentence or too_long or pause:
            lines.append(Line(text.strip(" ,;:，；："), start, word.end))
            buf = []
            if nxt is not None:
                start = nxt.start
    return lines


def lines_from_script(script: str, duration: float, max_chars: int) -> list[Line]:
    """Fallback when the TTS gave no word timings: split time by character count."""
    chunks: list[str] = []
    for sentence in sentences(script):
        words = sentence.split()
        buf = ""
        for w in words:
            if buf and len(buf) + len(w) + 1 > max_chars:
                chunks.append(buf)
                buf = w
            else:
                buf = f"{buf} {w}".strip()
        if buf:
            chunks.append(buf)
    total = sum(len(c) for c in chunks) or 1
    t = 0.0
    out = []
    for chunk in chunks:
        d = duration * len(chunk) / total
        out.append(Line(chunk, t, t + d))
        t += d
    return out


def find_font(name: str = "") -> str | None:
    if name:
        p = config.FONTS_DIR / Path(name).name
        if p.exists():
            return str(p)
    for p in sorted(config.FONTS_DIR.glob("*.[ot]tf")):
        return str(p)
    for cand in FONT_CANDIDATES:
        if Path(cand).exists():
            return cand
    return None


def list_fonts() -> list[str]:
    return sorted(p.name for p in config.FONTS_DIR.glob("*.[ot]tf"))


def _hex(color: str, fallback: tuple) -> tuple:
    color = color.lstrip("#")
    if len(color) == 6:
        try:
            return tuple(int(color[i : i + 2], 16) for i in (0, 2, 4)) + (255,)
        except ValueError:
            pass
    return fallback


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, max_width: int) -> list[str]:
    cjk = _is_cjk(text)
    units = list(text) if cjk else text.split()
    sep = "" if cjk else " "
    rows, row = [], ""
    for u in units:
        trial = f"{row}{sep}{u}" if row else u
        if draw.textlength(trial, font=font) <= max_width or not row:
            row = trial
        else:
            rows.append(row)
            row = u
    if row:
        rows.append(row)
    return rows


def render(
    lines: list[Line],
    out_dir: Path,
    width: int,
    height: int,
    style: dict,
) -> Path:
    """Render each line to a full-frame transparent PNG and write an ffconcat
    playlist that shows them at the right times. Returns the playlist path."""
    out_dir.mkdir(parents=True, exist_ok=True)
    font_path = find_font(style.get("font", ""))
    size = int(style.get("font_size", 60) * width / 1080)
    font = ImageFont.truetype(font_path, size) if font_path else ImageFont.load_default(size)
    fill = _hex(style.get("color", "#FFFFFF"), (255, 255, 255, 255))
    stroke_fill = _hex(style.get("stroke_color", "#000000"), (0, 0, 0, 255))
    stroke = max(1, int(style.get("stroke_width", 1.5) * size / 20))
    position = style.get("position", "bottom")
    box = bool(style.get("background", False))

    blank = out_dir / "blank.png"
    Image.new("RGBA", (width, height), (0, 0, 0, 0)).save(blank)

    entries: list[tuple[Path, float]] = []
    t = 0.0
    for idx, line in enumerate(lines):
        if line.start - t > 0.01:
            entries.append((blank, line.start - t))
        img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        rows = _wrap(draw, line.text, font, int(width * 0.86))
        line_h = int(size * 1.25)
        block_h = line_h * len(rows)
        if position == "top":
            y0 = int(height * 0.12)
        elif position == "center":
            y0 = (height - block_h) // 2
        else:
            y0 = int(height * 0.80) - block_h
        if box:
            widest = max(draw.textlength(r, font=font) for r in rows)
            pad = int(size * 0.35)
            draw.rounded_rectangle(
                [(width - widest) / 2 - pad, y0 - pad, (width + widest) / 2 + pad, y0 + block_h + pad / 2],
                radius=pad,
                fill=(0, 0, 0, 150),
            )
        for r, row in enumerate(rows):
            draw.text(
                (width / 2, y0 + r * line_h),
                row,
                font=font,
                fill=fill,
                anchor="ma",
                stroke_width=0 if box else stroke,
                stroke_fill=stroke_fill,
            )
        path = out_dir / f"sub_{idx:04d}.png"
        img.save(path, optimize=True)
        entries.append((path, max(line.end - line.start, 0.05)))
        t = line.end
    entries.append((blank, 1.0))

    playlist = out_dir / "subs.ffconcat"
    body = ["ffconcat version 1.0"]
    for path, dur in entries:
        body.append(f"file '{path.as_posix()}'")
        body.append(f"duration {dur:.3f}")
    # The concat demuxer ignores the last duration unless the file is repeated.
    body.append(f"file '{entries[-1][0].as_posix()}'")
    playlist.write_text("\n".join(body) + "\n", "utf-8")
    return playlist


def write_srt(lines: list[Line], path: Path) -> None:
    def ts(s: float) -> str:
        ms = int(round(s * 1000))
        h, ms = divmod(ms, 3_600_000)
        m, ms = divmod(ms, 60_000)
        sec, ms = divmod(ms, 1000)
        return f"{h:02d}:{m:02d}:{sec:02d},{ms:03d}"

    blocks = [f"{i}\n{ts(l.start)} --> {ts(l.end)}\n{l.text}\n" for i, l in enumerate(lines, 1)]
    path.write_text("\n".join(blocks), "utf-8")
