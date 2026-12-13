"""Stadium locations and roof types (see data/stadiums.csv)."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from importlib import resources

import pandas as pd

ROOF_TYPES = {"open", "retractable", "dome"}


@dataclass(frozen=True)
class Stadium:
    team: str
    name: str
    city: str
    state: str
    lat: float
    lon: float
    roof: str  # "open", "retractable" or "dome"
    tz: str  # IANA timezone name

    @property
    def is_outdoor(self) -> bool:
        return self.roof == "open"


@cache
def load_stadiums() -> dict[str, Stadium]:
    """Return home stadiums keyed by ESPN team abbreviation."""
    with resources.files("football_weather").joinpath("data/stadiums.csv").open() as f:
        df = pd.read_csv(f)
    bad = set(df["roof"]) - ROOF_TYPES
    if bad:
        raise ValueError(f"unknown roof types in stadiums.csv: {bad}")
    return {
        r.team: Stadium(r.team, r.stadium, r.city, r.state, float(r.lat), float(r.lon), r.roof, r.tz)
        for r in df.itertuples(index=False)
    }


def find_stadium(home_team: str, venue_name: str | None, neutral_site: bool) -> Stadium | None:
    """Find the stadium a game is played in.

    Regular games use the home team's stadium. Neutral-site games (international,
    etc.) are matched by venue name and return None when the venue isn't in the
    table, which is also how games outside the RRFS domain end up unresolved.
    """
    stadiums = load_stadiums()
    if not neutral_site and home_team in stadiums:
        return stadiums[home_team]
    if venue_name:
        for s in stadiums.values():
            if s.name.casefold() == venue_name.casefold():
                return s
    return None
