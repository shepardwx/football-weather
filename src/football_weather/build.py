"""Build the static site: fetch the schedule, render forecasts, write manifest.json.

    football-weather-build --out site

Loops over forecast hours rather than games: each hour's fields cover all of
CONUS, so one download serves every game valid at that hour. The GRIB data is
deleted as soon as it's decoded (see rrfs.fetch_hour).
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import os
import shutil
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from importlib import resources
from pathlib import Path

from . import rrfs
from .render import Crop, kickoff_label, make_crop, render_frame
from .schedule import Game, upcoming_games
from .stadiums import Stadium, find_stadium

log = logging.getLogger("football_weather")

# Status values written to manifest.json (the page shows a message for each).
FORECAST, PARTIAL, WAITING, INDOOR, UNKNOWN_VENUE = (
    "forecast", "partial", "waiting", "indoor", "unknown_venue")


@dataclass
class GamePlan:
    game: Game
    stadium: Stadium | None
    status: str
    message: str = ""
    fhrs: list[int] = field(default_factory=list)  # forecast hours to render
    frames: list[dict] = field(default_factory=list)
    crop: Crop | None = None


def window_hours(kickoff: datetime, pre: float, post: float) -> list[datetime]:
    """Whole UTC hours covering [kickoff - pre, kickoff + post]."""
    start = (kickoff - timedelta(hours=pre)).replace(minute=0, second=0, microsecond=0)
    end = kickoff + timedelta(hours=post)
    n = math.ceil((end - start).total_seconds() / 3600)
    return [start + timedelta(hours=i) for i in range(n + 1)]


def first_covering_cycle(window_end: datetime) -> datetime:
    """Earliest extended cycle whose f084 reaches `window_end`."""
    need = window_end - timedelta(hours=rrfs.MAX_FHR)
    init = need.replace(minute=0, second=0, microsecond=0)
    init += timedelta(hours=(-init.hour) % 6)
    if init < need:
        init += timedelta(hours=6)
    return init


def plan_game(game: Game, init: datetime, now: datetime, pre: float, post: float) -> GamePlan:
    stadium = find_stadium(game.home, game.venue_name, game.neutral_site)
    if stadium is None:
        return GamePlan(game, None, UNKNOWN_VENUE,
                        f"No forecast: {game.venue_name or 'venue'} is not in stadiums.csv"
                        " (international games are outside the RRFS domain).")
    if not stadium.is_outdoor:
        roof = "a retractable roof" if stadium.roof == "retractable" else "a dome"
        return GamePlan(game, stadium, INDOOR, f"Indoors: {stadium.name} has {roof}.")

    hours = window_hours(game.kickoff, pre, post)
    hours = [h for h in hours if h >= now.replace(minute=0, second=0, microsecond=0)]
    fhrs = [round((h - init).total_seconds() / 3600) for h in hours]
    fhrs = [f for f in fhrs if 0 <= f <= rrfs.MAX_FHR]
    if not fhrs:
        cyc = first_covering_cycle(game.kickoff + timedelta(hours=post))
        return GamePlan(game, stadium, WAITING,
                        f"Waiting for RRFS to come into range (expected with the "
                        f"{cyc:%HZ %a %b} {cyc.day} run).")
    status = FORECAST if len(fhrs) == len(hours) else PARTIAL
    msg = "" if status == FORECAST else "Forecast covers only part of the game window so far."
    return GamePlan(game, stadium, status, msg, fhrs)


def build(out: Path, now: datetime, init: datetime | None, days: int, pre: float, post: float,
          only: set[str] | None = None, published_url: str | None = None) -> dict | None:
    """Build the site into `out`. Returns the manifest, or None if skipped.

    With `published_url` (the live site's manifest.json), the build is skipped
    when that site already shows the newest RRFS cycle.
    """
    session = rrfs.make_session()
    games = upcoming_games(now, days=days, game_hours=post, session=session)
    if only:
        games = [g for g in games if g.id in only or g.home in only or g.away in only]
    init = init or rrfs.latest_extended_cycle(now, session=session)
    log.info("RRFS cycle %s, %d games", f"{init:%Y-%m-%d %HZ}", len(games))
    if published_url and _published_cycle(published_url, session) == init.isoformat():
        log.info("%s already shows this cycle; nothing to do", published_url)
        return None

    plans = [plan_game(g, init, now, pre, post) for g in games]
    by_hour: dict[int, list[GamePlan]] = defaultdict(list)
    for p in plans:
        for f in p.fhrs:
            by_hour[f].append(p)

    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)

    grid = None
    for fhr in sorted(by_hour):
        log.info("f%03d: %d game(s)", fhr, len(by_hour[fhr]))
        fields = rrfs.fetch_hour(init, fhr, session=session, grid=grid)
        grid = fields.grid
        for p in by_hour[fhr]:
            if p.crop is None:
                p.crop = make_crop(grid, p.stadium)
            rel = Path("games") / p.game.id / f"f{fhr:03d}.png"
            summary = render_frame(fields, p.crop, p.game, p.stadium, out / rel)
            p.frames.append({
                "fhr": fhr,
                "valid": fields.valid.isoformat(),
                "label": kickoff_label(fields.valid, p.game.kickoff),
                "image": rel.as_posix(),
                "at_stadium": summary,
            })
        del fields  # free this hour's arrays before fetching the next

    manifest = {
        "generated": now.isoformat(),
        "cycle": {"init": init.isoformat(), "max_fhr": rrfs.MAX_FHR,
                  "valid_end": (init + timedelta(hours=rrfs.MAX_FHR)).isoformat()},
        "games": [_game_entry(p) for p in plans],
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2))
    web = resources.files("football_weather").joinpath("web")
    for item in web.iterdir():
        if item.is_file():
            (out / item.name).write_bytes(item.read_bytes())
    log.info("wrote %s", out)
    return manifest


def _published_cycle(url: str, session) -> str | None:
    """RRFS init time shown by the live site, or None if it can't be read."""
    try:
        resp = session.get(url, timeout=30)
        resp.raise_for_status()
        return resp.json()["cycle"]["init"]
    except Exception as exc:  # first deploy, site down, bad JSON: just rebuild
        log.info("could not read %s (%s); building", url, exc)
        return None


def _game_entry(p: GamePlan) -> dict:
    g, s = p.game, p.stadium
    return {
        "id": g.id, "name": g.name, "away": g.away, "home": g.home, "week": g.week,
        "kickoff": g.kickoff.isoformat(),
        "venue": s.name if s else g.venue_name,
        "city": f"{s.city}, {s.state}" if s else g.venue_city,
        "lat": s.lat if s else None, "lon": s.lon if s else None,
        "roof": s.roof if s else None, "tz": s.tz if s else None,
        "status": p.status, "message": p.message,
        "frames": sorted(p.frames, key=lambda f: f["fhr"]),
    }


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=Path("site"), help="output directory (replaced)")
    ap.add_argument("--cycle", help="RRFS init time as YYYYMMDDHH (default: latest extended run)")
    ap.add_argument("--days", type=int, default=8, help="days of schedule to include")
    ap.add_argument("--pre", type=float, default=2, help="hours before kickoff to render")
    ap.add_argument("--post", type=float, default=4, help="hours after kickoff to render")
    ap.add_argument("--only", help="comma-separated game ids or team abbreviations (for testing)")
    ap.add_argument("--skip-if-published", metavar="URL",
                    help="live manifest.json URL; skip the build if it already shows the latest cycle")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    init = (datetime.strptime(args.cycle, "%Y%m%d%H").replace(tzinfo=timezone.utc)
            if args.cycle else None)
    only = set(args.only.split(",")) if args.only else None
    manifest = build(args.out, datetime.now(timezone.utc), init, args.days, args.pre, args.post,
                     only, args.skip_if_published)
    # In GitHub Actions, tell later steps whether there is a new site to deploy.
    if gh_output := os.environ.get("GITHUB_OUTPUT"):
        with open(gh_output, "a") as f:
            f.write(f"built={'true' if manifest is not None else 'false'}\n")


if __name__ == "__main__":
    main()
