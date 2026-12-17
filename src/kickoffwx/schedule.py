"""Upcoming NFL games from ESPN's public scoreboard API."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import requests

SCOREBOARD_URL = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard"
# ESPN buckets games by US Eastern calendar date (a 8:15 PM ET game on Monday
# is listed under Monday even though it kicks off Tuesday in UTC).
ESPN_TZ = ZoneInfo("America/New_York")
FINISHED = {"STATUS_FINAL", "STATUS_CANCELED", "STATUS_POSTPONED"}


@dataclass(frozen=True)
class Game:
    id: str
    kickoff: datetime  # timezone-aware, UTC
    away: str
    home: str
    venue_name: str | None
    venue_city: str | None
    venue_country: str | None
    neutral_site: bool
    status: str
    week: int | None

    @property
    def name(self) -> str:
        return f"{self.away} @ {self.home}"


def _parse_event(event: dict, week: int | None) -> Game:
    comp = event["competitions"][0]
    teams = {c["homeAway"]: c["team"]["abbreviation"] for c in comp["competitors"]}
    venue = comp.get("venue") or {}
    address = venue.get("address") or {}
    kickoff = datetime.fromisoformat(event["date"].replace("Z", "+00:00"))
    return Game(
        id=str(event["id"]),
        kickoff=kickoff,
        away=teams["away"],
        home=teams["home"],
        venue_name=venue.get("fullName"),
        venue_city=address.get("city"),
        venue_country=address.get("country"),
        neutral_site=bool(comp.get("neutralSite")),
        status=event["status"]["type"]["name"],
        week=week,
    )


def fetch_games_on(date, session: requests.Session | None = None) -> list[Game]:
    """Games ESPN lists on one Eastern-time calendar date."""
    http = session or requests
    resp = http.get(SCOREBOARD_URL, params={"dates": f"{date:%Y%m%d}"}, timeout=30)
    resp.raise_for_status()
    data = resp.json()
    week = (data.get("week") or {}).get("number")
    return [_parse_event(e, week) for e in data.get("events", [])]


def upcoming_games(
    now: datetime, days: int = 8, game_hours: float = 4.0, session: requests.Session | None = None
) -> list[Game]:
    """Games that are in progress or kick off within the next `days` days.

    ESPN's endpoint rejects date ranges, so this asks for one day at a time.
    """
    session = session or requests.Session()
    today = now.astimezone(ESPN_TZ).date()
    games: dict[str, Game] = {}
    for offset in range(days):
        for g in fetch_games_on(today + timedelta(days=offset), session):
            if g.status in FINISHED or g.kickoff + timedelta(hours=game_hours) < now:
                continue
            games[g.id] = g
    return sorted(games.values(), key=lambda g: (g.kickoff, g.id))
