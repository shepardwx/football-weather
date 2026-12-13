"""Render one forecast frame (composite reflectivity) zoomed on a stadium."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import warnings

import matplotlib

matplotlib.use("Agg")
# Natural Earth 10m geometries trigger a harmless shapely warning on every draw.
warnings.filterwarnings("ignore", "invalid value encountered in create_collection", RuntimeWarning)

import cartopy.crs as ccrs  # noqa: E402
import cartopy.feature as cfeature  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib.colors import BoundaryNorm, ListedColormap  # noqa: E402

from .rrfs import Grid, HourFields, earth_relative_wind  # noqa: E402
from .schedule import Game  # noqa: E402
from .stadiums import Stadium  # noqa: E402

# NWS-style reflectivity palette, 5 dBZ bins from 5 to 75+.
REFL_LEVELS = list(range(5, 80, 5))
REFL_COLORS = [
    "#04e9e7", "#019ff4", "#0300f4", "#02fd02", "#01c501", "#008e00", "#fdf802",
    "#e5bc00", "#fd9500", "#fd0000", "#d40000", "#bc0000", "#f800fd", "#9854c6",
]
REFL_CMAP = ListedColormap(REFL_COLORS)
REFL_CMAP.set_over("#fdfdfd")
REFL_NORM = BoundaryNorm(REFL_LEVELS, REFL_CMAP.N)

HALF_HEIGHT_DEG = 1.5  # map extends this far north and south of the stadium

COMPASS = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
           "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]


@dataclass(frozen=True)
class Crop:
    """Index window into the model grid around one stadium."""

    rows: slice
    cols: slice
    extent: tuple[float, float, float, float]  # lon0, lon1, lat0, lat1
    point: tuple[int, int]  # grid indices nearest the stadium, within the crop


def make_crop(grid: Grid, stadium: Stadium, half_height: float = HALF_HEIGHT_DEG) -> Crop:
    half_width = half_height / np.cos(np.radians(stadium.lat))  # keep the map roughly square
    extent = (stadium.lon - half_width, stadium.lon + half_width,
              stadium.lat - half_height, stadium.lat + half_height)
    pad = 0.3
    inside = ((grid.lat >= extent[2] - pad) & (grid.lat <= extent[3] + pad)
              & (grid.lon >= extent[0] - pad) & (grid.lon <= extent[1] + pad))
    rows, cols = np.where(inside.any(axis=1))[0], np.where(inside.any(axis=0))[0]
    if rows.size == 0 or cols.size == 0:
        raise ValueError(f"{stadium.name} is outside the RRFS grid")
    rs, cs = slice(rows[0], rows[-1] + 1), slice(cols[0], cols[-1] + 1)
    dist = (grid.lat[rs, cs] - stadium.lat) ** 2 + (
        (grid.lon[rs, cs] - stadium.lon) * np.cos(np.radians(stadium.lat))) ** 2
    point = np.unravel_index(np.argmin(dist), dist.shape)
    return Crop(rs, cs, extent, (int(point[0]), int(point[1])))


def point_summary(fields: HourFields, crop: Crop, stadium: Stadium) -> dict:
    """Model values at the grid point nearest the stadium."""
    r, c = crop.point
    at = {k: float(v[crop.rows, crop.cols][r, c]) for k, v in fields.data.items()}
    u, v = at["u10"], at["v10"]
    if fields.winds_grid_relative:
        u, v = earth_relative_wind(u, v, stadium.lon, fields.grid)
    speed = np.hypot(u, v) * 2.23694
    direction = (270 - np.degrees(np.arctan2(v, u))) % 360  # direction wind blows from
    ptypes = [label for key, label in (("csnow", "Snow"), ("cicep", "Sleet"),
                                       ("cfrzr", "Freezing rain"), ("crain", "Rain"))
              if at.get(key, 0) >= 0.5]
    return {
        "temp_f": round((at["t2m"] - 273.15) * 9 / 5 + 32),
        "wind_mph": round(speed),
        "wind_dir": COMPASS[int((direction + 11.25) // 22.5) % 16],
        "gust_mph": round(at["gust"] * 2.23694),
        "precip": " / ".join(ptypes) if ptypes else "None",
        "refc_dbz": round(at["refc"]),
    }


def kickoff_label(valid: datetime, kickoff: datetime) -> str:
    minutes = round((valid - kickoff).total_seconds() / 60)
    if minutes == 0:
        return "Kickoff"
    sign = "+" if minutes > 0 else "−"
    h, m = divmod(abs(minutes), 60)
    return f"Kickoff {sign}{h}:{m:02d}"


def _fmt_local(t: datetime, tz: ZoneInfo) -> str:
    local = t.astimezone(tz)
    return f"{local:%I %p %Z %a} {local.day} {local:%b}".lstrip("0")


# Old-school plot style: no antialiasing anywhere, plain monospace text.
ROUGH_STYLE = {
    "lines.antialiased": False,
    "patch.antialiased": False,
    "text.antialiased": False,
    "font.family": "monospace",
    "font.size": 10,
}

COUNTIES = cfeature.NaturalEarthFeature("cultural", "admin_2_counties", "10m", facecolor="none")


def _save_gif(fig, out_path: Path, colors: int = 64) -> None:
    """Save the figure as a palette GIF, like plots from the 1990s."""
    from PIL import Image

    fig.canvas.draw()
    rgb = np.asarray(fig.canvas.buffer_rgba())[..., :3]
    img = Image.fromarray(rgb).quantize(colors=colors, method=Image.Quantize.MEDIANCUT,
                                        dither=Image.Dither.NONE)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path)


def render_frame(fields: HourFields, crop: Crop, game: Game, stadium: Stadium,
                 out_path: Path) -> dict:
    """Draw one frame to `out_path` (a .gif) and return the stadium point summary."""
    tz = ZoneInfo(stadium.tz)
    lat = fields.grid.lat[crop.rows, crop.cols]
    lon = fields.grid.lon[crop.rows, crop.cols]
    refc = np.ma.masked_less(fields.data["refc"][crop.rows, crop.cols], REFL_LEVELS[0])
    summary = point_summary(fields, crop, stadium)

    with plt.rc_context(ROUGH_STYLE):
        proj = ccrs.LambertConformal(central_longitude=stadium.lon,
                                     central_latitude=stadium.lat)
        fig = plt.figure(figsize=(8, 8.6), dpi=100, facecolor="white")
        ax = fig.add_axes([0.04, 0.15, 0.92, 0.72], projection=proj)
        ax.set_extent(crop.extent, crs=ccrs.PlateCarree())
        ax.set_facecolor("white")

        mesh = ax.pcolormesh(lon, lat, refc, cmap=REFL_CMAP, norm=REFL_NORM, shading="nearest",
                             antialiased=False, transform=ccrs.PlateCarree(), zorder=1)

        ax.add_feature(COUNTIES, linewidth=0.5, edgecolor="#808080", zorder=2)
        ax.add_feature(cfeature.LAKES.with_scale("10m"), facecolor="none", linewidth=1,
                       edgecolor="black", zorder=2)
        ax.add_feature(cfeature.COASTLINE.with_scale("10m"), linewidth=1, edgecolor="black",
                       zorder=3)
        ax.add_feature(cfeature.STATES.with_scale("10m"), linewidth=2, edgecolor="black",
                       zorder=3)
        ax.add_feature(cfeature.BORDERS.with_scale("10m"), linewidth=2, edgecolor="black",
                       zorder=3)
        ax.spines["geo"].set_linewidth(2)

        ax.plot(stadium.lon, stadium.lat, marker="x", markersize=12, markeredgewidth=3,
                color="red", transform=ccrs.PlateCarree(), zorder=5)
        ax.text(stadium.lon, stadium.lat - 0.06, stadium.name.upper(), ha="center", va="top",
                fontsize=10, fontweight="bold", transform=ccrs.PlateCarree(), zorder=5)

        init, valid = fields.init, fields.valid
        fig.text(0.04, 0.965, "RRFS 3km   Composite Reflectivity (dBZ)", fontsize=12)
        fig.text(0.04, 0.935, f"Init:  {init:%HZ %a} {init.day} {init:%b %Y}   Fcst: {fields.fhr} h")
        fig.text(0.04, 0.91, f"Valid: {valid:%HZ %a} {valid.day} {valid:%b %Y}"
                             f" ({_fmt_local(valid, tz)})")
        fig.text(0.96, 0.965, game.name, fontsize=12, fontweight="bold", ha="right")
        fig.text(0.96, 0.935, kickoff_label(valid, game.kickoff), ha="right")
        fig.text(0.96, 0.91, f"{stadium.city}, {stadium.state}", ha="right")

        cax = fig.add_axes([0.04, 0.11, 0.92, 0.022])
        cb = fig.colorbar(mesh, cax=cax, orientation="horizontal", ticks=REFL_LEVELS,
                          extend="max", drawedges=True)
        cb.outline.set_linewidth(1)
        cb.dividers.set_linewidth(1)

        s = summary
        fig.text(0.04, 0.05, f"AT STADIUM: {s['temp_f']}F  WIND {s['wind_dir']} "
                             f"{s['wind_mph']} MPH G{s['gust_mph']}  PRECIP: {s['precip'].upper()}",
                 fontsize=11)
        fig.text(0.04, 0.015, "Data: NOAA RRFS via AWS Open Data", fontsize=8)

        _save_gif(fig, out_path)
        plt.close(fig)
    return summary
