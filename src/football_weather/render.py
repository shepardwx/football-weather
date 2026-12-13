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
    return f"{local:%a %b} {local.day}, {local:%I:%M %p}".replace(" 0", " ") + f" {local:%Z}"


def render_frame(fields: HourFields, crop: Crop, game: Game, stadium: Stadium,
                 out_path: Path) -> dict:
    """Draw one frame to `out_path` and return the stadium point summary."""
    tz = ZoneInfo(stadium.tz)
    lat = fields.grid.lat[crop.rows, crop.cols]
    lon = fields.grid.lon[crop.rows, crop.cols]
    refc = np.ma.masked_less(fields.data["refc"][crop.rows, crop.cols], REFL_LEVELS[0])
    summary = point_summary(fields, crop, stadium)

    proj = ccrs.LambertConformal(central_longitude=stadium.lon, central_latitude=stadium.lat)
    fig = plt.figure(figsize=(8, 8.6), dpi=100)
    ax = fig.add_axes([0.03, 0.14, 0.94, 0.76], projection=proj)
    ax.set_extent(crop.extent, crs=ccrs.PlateCarree())
    ax.set_facecolor("#e9e9e4")
    ax.add_feature(cfeature.OCEAN.with_scale("10m"), facecolor="#cfdbe3", zorder=0)
    ax.add_feature(cfeature.LAKES.with_scale("10m"), facecolor="#cfdbe3", zorder=0)

    mesh = ax.pcolormesh(lon, lat, refc, cmap=REFL_CMAP, norm=REFL_NORM,
                         shading="nearest", transform=ccrs.PlateCarree(), zorder=1)

    ax.add_feature(cfeature.COASTLINE.with_scale("10m"), linewidth=0.7, edgecolor="#333", zorder=2)
    ax.add_feature(cfeature.STATES.with_scale("10m"), linewidth=0.6, edgecolor="#555", zorder=2)
    ax.add_feature(cfeature.BORDERS.with_scale("10m"), linewidth=0.8, edgecolor="#333", zorder=2)

    ax.plot(stadium.lon, stadium.lat, marker="*", markersize=18, color="black",
            markeredgecolor="white", markeredgewidth=1.5, transform=ccrs.PlateCarree(), zorder=5)
    ax.text(stadium.lon, stadium.lat - 0.07, stadium.name, ha="center", va="top", fontsize=9,
            fontweight="bold", transform=ccrs.PlateCarree(), zorder=5,
            bbox=dict(boxstyle="round,pad=0.2", facecolor="white", alpha=0.8, linewidth=0))

    init_str = f"{fields.init:%HZ %a %b} {fields.init.day}"
    fig.text(0.03, 0.965, "RRFS 3 km composite reflectivity (dBZ)", fontsize=13, fontweight="bold")
    fig.text(0.03, 0.935, f"Init {init_str}  ·  Forecast hour {fields.fhr}", fontsize=10)
    fig.text(0.97, 0.965, f"{game.name}", fontsize=13, fontweight="bold", ha="right")
    fig.text(0.97, 0.935,
             f"Valid {_fmt_local(fields.valid, tz)}  ·  {kickoff_label(fields.valid, game.kickoff)}",
             fontsize=10, ha="right")

    cax = fig.add_axes([0.03, 0.105, 0.94, 0.018])
    fig.colorbar(mesh, cax=cax, orientation="horizontal", ticks=REFL_LEVELS, extend="max")
    cax.tick_params(labelsize=8)

    s = summary
    fig.text(0.5, 0.045,
             f"At the stadium:  {s['temp_f']}°F   ·   Wind {s['wind_dir']} {s['wind_mph']} mph,"
             f" gusts {s['gust_mph']}   ·   Precip: {s['precip']}",
             ha="center", fontsize=11)
    fig.text(0.97, 0.008, "Data: NOAA RRFS (operational) via AWS Open Data", fontsize=7,
             ha="right", color="#666")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path)
    plt.close(fig)
    return summary
