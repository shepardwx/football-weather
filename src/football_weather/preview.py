"""Link-preview images (Open Graph / X cards) for each game's loop page.

The radar frames are nearly square, but X and most other sites crop large
link previews to about 1.9:1.  So each game gets its own 1200x630 card: the
kickoff frame on the left, the matchup and kickoff conditions on the right.
Cards are drawn from frames already on disk, so they cost no RRFS downloads.
"""

from __future__ import annotations

from datetime import datetime
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from matplotlib import font_manager
from PIL import Image, ImageDraw, ImageFont

W, H = 1200, 630
BG = (20, 24, 38)
FG = (240, 242, 248)
DIM = (160, 168, 190)
ACCENT = (67, 235, 205)   # the forecast-cell color from the table
PAD = 44

STATIC = Path(__file__).parent / "static"


@lru_cache(maxsize=None)
def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    # DejaVu Sans ships with matplotlib, so this works the same locally and in CI.
    path = font_manager.findfont(font_manager.FontProperties(
        family="DejaVu Sans", weight="bold" if bold else "normal"))
    return ImageFont.truetype(path, size)


def conditions(g: dict, frame: dict) -> tuple[str, str]:
    """(kickoff conditions, what changes later in the game) as plain text."""
    s = frame["at_stadium"]
    wind = f"{s['wind_dir']} {s['wind_mph']} mph"
    if s["gust_mph"] > s["wind_mph"] + 5:
        wind += f", gusts {s['gust_mph']}"
    now = f"{s['temp_f']}°F, wind {wind}"
    if s["precip"] != "None":
        now += f", {s['precip'].lower()}"
    later = ""
    if s["precip"] == "None":
        after = [f for f in g["frames"] if f["valid"] > frame["valid"]]
        types = [f["at_stadium"]["precip"] for f in after if f["at_stadium"]["precip"] != "None"]
        if types:
            later = f"{types[0].capitalize()} later in the game"
    return now, later


def _kickoff_local(g: dict) -> str:
    tz = ZoneInfo(g.get("tz") or "America/New_York")
    k = datetime.fromisoformat(g["kickoff"]).astimezone(tz)
    hour = k.strftime("%I").lstrip("0")
    return f"{k:%a %b} {k.day}, {hour}:{k:%M %p %Z}"


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, width: int) -> list[str]:
    lines, line = [], ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if draw.textlength(trial, font=font) <= width or not line:
            line = trial
        else:
            lines.append(line)
            line = word
    return lines + [line] if line else lines


def write_card(site: Path, g: dict, frame: dict, dest: Path, handle: str) -> None:
    card = Image.new("RGB", (W, H), BG)

    radar = Image.open(site / frame["image"]).convert("RGB")
    radar.thumbnail((W, H), Image.LANCZOS)
    card.paste(radar, (0, (H - radar.height) // 2))

    draw = ImageDraw.Draw(card)
    x = radar.width + PAD
    width = W - x - PAD
    draw.rectangle((radar.width, 0, radar.width + 6, H), fill=ACCENT)

    icon = Image.open(STATIC / "icon-192.png").convert("RGBA").resize((72, 72), Image.LANCZOS)
    card.paste(icon, (x, PAD), icon)
    draw.text((x + 88, PAD + 36), handle, font=_font(28, True), fill=DIM, anchor="lm")

    y = PAD + 120
    draw.text((x, y), g["name"], font=_font(64, True), fill=FG)
    y += 84
    for line in _wrap(draw, f"{g['venue']} · {g['city']}", _font(26), width):
        draw.text((x, y), line, font=_font(26), fill=DIM)
        y += 34
    draw.text((x, y), _kickoff_local(g), font=_font(26), fill=DIM)
    y += 62

    now, later = conditions(g, frame)
    draw.text((x, y), "AT KICKOFF", font=_font(22, True), fill=ACCENT)
    y += 34
    for line in _wrap(draw, now, _font(34, True), width):
        draw.text((x, y), line, font=_font(34, True), fill=FG)
        y += 44
    if later:
        y += 6
        for line in _wrap(draw, later, _font(28), width):
            draw.text((x, y), line, font=_font(28), fill=FG)
            y += 36

    draw.text((x, H - PAD), "NOAA RRFS 3 km forecast", font=_font(22), fill=DIM, anchor="ls")

    dest.parent.mkdir(parents=True, exist_ok=True)
    card.save(dest, optimize=True)
