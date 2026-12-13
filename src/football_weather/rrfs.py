"""Fetch selected fields from operational RRFS output on AWS.

RRFS (operational since 2026-11-03) is published to the NOAA Open Data
Dissemination bucket ``noaa-rrfs-ops-pds``. Each forecast-hour GRIB2 file has a
``.idx`` sidecar listing every field and its byte offset, so we download only
the fields we need with HTTP Range requests (a few MB instead of ~350 MB).

A byte range selects whole fields, not regions: each field covers the full
CONUS domain. Cropping to a stadium happens after decoding.
"""

from __future__ import annotations

import re
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import eccodes
import numpy as np
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

BUCKET_URL = "https://noaa-rrfs-ops-pds.s3.amazonaws.com"
EXTENDED_CYCLES = (0, 6, 12, 18)  # these cycles run to f084; the others stop at f018
MAX_FHR = 84

# name -> (GRIB variable, level) as written in the .idx file
FIELDS: dict[str, tuple[str, str]] = {
    "refc": ("REFC", "entire atmosphere (considered as a single layer)"),
    "t2m": ("TMP", "2 m above ground"),
    "u10": ("UGRD", "10 m above ground"),
    "v10": ("VGRD", "10 m above ground"),
    "gust": ("GUST", "surface"),
    "crain": ("CRAIN", "surface"),
    "csnow": ("CSNOW", "surface"),
    "cfrzr": ("CFRZR", "surface"),
    "cicep": ("CICEP", "surface"),
}


def make_session() -> requests.Session:
    session = requests.Session()
    retry = Retry(total=5, backoff_factor=1.0, status_forcelist=(429, 500, 502, 503, 504))
    session.mount("https://", HTTPAdapter(max_retries=retry))
    return session


def grib_url(init: datetime, fhr: int, domain: str = "conus") -> str:
    return (
        f"{BUCKET_URL}/rrfs.{init:%Y%m%d}/{init:%H}/"
        f"rrfs.t{init:%H}z.2dfld.3km.f{fhr:03d}.{domain}.grib2"
    )


def latest_extended_cycle(
    now: datetime | None = None, lookback_hours: int = 48, session: requests.Session | None = None
) -> datetime:
    """Most recent 00/06/12/18Z cycle whose final hour (f084) has been published."""
    session = session or make_session()
    now = now or datetime.now(timezone.utc)
    init = now.replace(minute=0, second=0, microsecond=0, hour=now.hour - now.hour % 6)
    oldest = now - timedelta(hours=lookback_hours)
    while init >= oldest:
        if session.head(grib_url(init, MAX_FHR) + ".idx", timeout=30).status_code == 200:
            return init
        init -= timedelta(hours=6)
    raise RuntimeError(f"no complete extended RRFS cycle found in the last {lookback_hours} h")


def _byte_ranges(idx_text: str, names: list[str]) -> list[tuple[str, int, int | None]]:
    """Return (name, start, end_inclusive_or_None) for each requested field."""
    lines = [ln for ln in idx_text.splitlines() if ln.strip()]
    offsets = [int(ln.split(":")[1]) for ln in lines]
    found = []
    for name in names:
        var, level = FIELDS[name]
        # Match the instantaneous field only ("anl" or "N hour fcst"), not averages.
        pattern = re.compile(rf":{re.escape(var)}:{re.escape(level)}:(anl|\d+ hour fcst):")
        hits = [i for i, ln in enumerate(lines) if pattern.search(ln)]
        if len(hits) != 1:
            raise ValueError(f"expected one {var}:{level} in idx, found {len(hits)}")
        i = hits[0]
        end = offsets[i + 1] - 1 if i + 1 < len(offsets) else None
        found.append((name, offsets[i], end))
    return found


@dataclass
class Grid:
    lat: np.ndarray  # (ny, nx)
    lon: np.ndarray  # (ny, nx), -180..180
    lov: float  # Lambert orientation longitude, degrees
    cone: float  # Lambert cone constant, for rotating grid-relative winds


def _grid_from_message(gid) -> Grid:
    ny, nx = eccodes.codes_get(gid, "Ny"), eccodes.codes_get(gid, "Nx")
    lat = eccodes.codes_get_array(gid, "latitudes").reshape(ny, nx)
    lon = eccodes.codes_get_array(gid, "longitudes").reshape(ny, nx)
    lon = np.where(lon > 180, lon - 360, lon)
    lov = eccodes.codes_get(gid, "LoVInDegrees")
    lov = lov - 360 if lov > 180 else lov
    lat1 = np.radians(eccodes.codes_get(gid, "Latin1InDegrees"))
    lat2 = np.radians(eccodes.codes_get(gid, "Latin2InDegrees"))
    if np.isclose(lat1, lat2):
        cone = np.sin(lat1)
    else:
        cone = np.log(np.cos(lat1) / np.cos(lat2)) / np.log(
            np.tan(np.pi / 4 + lat2 / 2) / np.tan(np.pi / 4 + lat1 / 2)
        )
    return Grid(lat, lon, float(lov), float(cone))


@dataclass
class HourFields:
    init: datetime
    fhr: int
    grid: Grid
    data: dict[str, np.ndarray]  # name -> (ny, nx) float32, NaN where missing
    winds_grid_relative: bool

    @property
    def valid(self) -> datetime:
        return self.init + timedelta(hours=self.fhr)


def fetch_hour(
    init: datetime,
    fhr: int,
    names: list[str] | None = None,
    session: requests.Session | None = None,
    workdir: Path | None = None,
    grid: Grid | None = None,
) -> HourFields:
    """Download, decode, then delete the requested fields for one forecast hour.

    Pass `grid` from a previous call to skip recomputing lat/lon (the grid is
    the same for every hour).
    """
    session = session or make_session()
    names = names or list(FIELDS)
    url = grib_url(init, fhr)
    idx = session.get(url + ".idx", timeout=30)
    idx.raise_for_status()
    ranges = _byte_ranges(idx.text, names)

    data: dict[str, np.ndarray] = {}
    grid_relative = False
    with tempfile.TemporaryDirectory(dir=workdir, prefix="rrfs_") as tmp:
        path = Path(tmp) / "fields.grib2"
        with path.open("wb") as f:
            for _, start, end in ranges:
                rng = f"bytes={start}-{'' if end is None else end}"
                resp = session.get(url, headers={"Range": rng}, timeout=120)
                resp.raise_for_status()
                f.write(resp.content)

        with path.open("rb") as f:
            for name, _, _ in ranges:
                gid = eccodes.codes_grib_new_from_file(f)
                if gid is None:
                    raise ValueError(f"missing GRIB message for {name} in {url}")
                try:
                    if grid is None:
                        grid = _grid_from_message(gid)
                    ny, nx = grid.lat.shape
                    values = eccodes.codes_get_values(gid).astype(np.float32)
                    if eccodes.codes_get(gid, "bitmapPresent"):
                        values[values == eccodes.codes_get(gid, "missingValue")] = np.nan
                    data[name] = values.reshape(ny, nx)
                    if name in ("u10", "v10"):
                        grid_relative = bool(eccodes.codes_get(gid, "uvRelativeToGrid"))
                finally:
                    eccodes.codes_release(gid)
        # The temporary directory, and the GRIB file in it, is deleted here.

    return HourFields(init, fhr, grid, data, grid_relative)


def earth_relative_wind(u: float, v: float, lon: float, grid: Grid) -> tuple[float, float]:
    """Rotate grid-relative Lambert conformal winds to earth-relative at `lon`."""
    angle = np.radians(grid.cone * (((lon - grid.lov) + 180) % 360 - 180))
    return (
        float(np.cos(angle) * u + np.sin(angle) * v),
        float(-np.sin(angle) * u + np.cos(angle) * v),
    )
